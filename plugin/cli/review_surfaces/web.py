"""The browser as a review surface, through the note service.

A review opens as one address in the human's default browser,
`<service address>/r/<id>/<token>`: the review bar, which the service
(`reviewserve`) builds here with `bar_html`. The bar has one tab per listed
document. A document that is an `.html` page shows its page, served with the
note layer; every document has Approve, Needs changes with a note box, and a
control that opens its Markdown record in the editor named by `markdown_editor`
in `meta/plugin.yaml`. An answer is written to the same review files the
Obsidian add-on writes (`reviewlib.answer_document`). The bar carries one Done
button that approves every document and closes the review
(`reviewlib.finish`); it is off while Compass works on a send. The bar of a
closed review says "Review finished" and has Done, Approve and Needs changes
off.

The browser is configured for a document when the document sits below a
`.compass` vault whose `meta/plugin.yaml` names `web` as `review_editor`. The
request's `file` is relative to the vault. Delivering a
review starts the service when none answers and opens the review's address.
"""

import html
import re
import sys
import webbrowser
from pathlib import Path, PurePosixPath

import reviewlib
import vaultlib
from review_surfaces import vscode

NAME = "web"
label = "Browser"
TITLE_BYTES = 256 * 1024
TITLE_CHARS = 200
UNTITLED_QUESTION = "Approve this, or ask for changes?"
VERDICT_WORDS = {"approved": "Approved", "changes": "Needs changes"}
_HTML_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)

BAR_STYLE = """
:root { color-scheme: dark; }
* { box-sizing: border-box; }
html, body { height: 100%; margin: 0; }
body { display: flex; flex-direction: column; background: #0e1116; color: #e6e9ef;
  font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
.top { display: flex; align-items: flex-end; gap: 12px; background: #151a22;
  border-bottom: 1px solid #262e3a; }
[role=tablist] { flex: 1; min-width: 0; display: flex; gap: 4px; padding: 8px 12px 0;
  overflow-x: auto; }
.finish { display: flex; align-items: center; gap: 12px; padding: 0 12px 6px; }
.finish .done-note { margin: 0; color: #aab3c2; font-size: 13px; }
.finish .finished { margin: 0; color: #6fd39b; font-weight: 600; }
button[data-action=done] { background: #2b4f9e; border-color: #3a66c4; color: #ffffff; }
[role=tab] { background: transparent; color: #aab3c2; border: 1px solid transparent;
  border-bottom: none; border-radius: 8px 8px 0 0; padding: 8px 14px; font: inherit;
  cursor: pointer; white-space: nowrap; }
[role=tab][aria-selected=true] { background: #0e1116; color: #ffffff; border-color: #262e3a; }
[role=tab]:focus-visible, button:focus-visible, textarea:focus-visible { outline: 2px solid #7aa7ff;
  outline-offset: 2px; }
[role=tabpanel] { flex: 1; display: flex; flex-direction: column; min-height: 0; }
[role=tabpanel][hidden] { display: none; }
.stage { flex: 1; min-height: 0; display: flex; }
.stage iframe { flex: 1; border: 0; background: #ffffff; }
.decision { margin: auto; max-width: 42rem; padding: 32px; text-align: center; }
.decision .callout { display: inline-block; padding: 2px 12px; border-radius: 999px;
  background: #1d2a44; color: #9dc0ff; font-size: 13px; letter-spacing: .04em; text-transform: uppercase; }
.decision .question { margin: 16px 0 0; font-size: 26px; line-height: 1.3; }
.decision .record { margin: 12px 0 0; color: #8d97a8; }
.controls { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px; padding: 12px;
  background: #151a22; border-top: 1px solid #262e3a; }
.controls label { flex: 1 1 18rem; display: flex; flex-direction: column; gap: 4px; color: #aab3c2;
  font-size: 13px; }
.controls textarea { min-height: 3.2em; resize: vertical; background: #0e1116; color: #e6e9ef;
  border: 1px solid #323c4b; border-radius: 8px; padding: 8px 10px; font: inherit; }
button { font: inherit; border-radius: 8px; padding: 9px 16px; cursor: pointer;
  border: 1px solid #323c4b; background: #1b212b; color: #e6e9ef; }
button[data-action=approve] { background: #1f6f43; border-color: #2a8f58; color: #ffffff; }
button[data-action=changes] { background: #8a5a14; border-color: #b0771d; color: #ffffff; }
button:disabled { opacity: .55; cursor: default; }
.state { flex-basis: 100%; margin: 0; min-height: 1.5em; color: #aab3c2; }
.state[data-verdict=approved] { color: #6fd39b; }
.state[data-verdict=changes] { color: #f0b45a; }
"""

BAR_SCRIPT = r"""
(function () {
  var base = location.pathname.replace(/\/+$/, "");
  var tabs = Array.prototype.slice.call(document.querySelectorAll('[role=tab]'));
  var words = { approved: "Approved", changes: "Needs changes" };
  function panel(i) { return document.getElementById("panel-" + i); }
  function say(i, text, verdict) {
    var line = panel(i).querySelector(".state");
    line.textContent = text;
    if (verdict) line.setAttribute("data-verdict", verdict); else line.removeAttribute("data-verdict");
  }
  function show(i) {
    tabs.forEach(function (tab) {
      var on = tab.getAttribute("data-document") === String(i);
      tab.setAttribute("aria-selected", on ? "true" : "false");
      tab.tabIndex = on ? 0 : -1;
      panel(tab.getAttribute("data-document")).hidden = !on;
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
      if (result.status === 200 || result.status === 410) { location.reload(); return; }
      doneButton.disabled = false;
      doneNote.textContent = result.status === 409
        ? "Compass is still working on your send. Done is ready when it is done."
        : "Not finished. Run compass review --serve.";
    }).catch(function () {
      doneButton.disabled = false;
      doneNote.textContent = "Not finished. Run compass review --serve.";
    });
  }
  function waitForCompass() {
    fetch(base, { cache: "no-store", referrerPolicy: "no-referrer" }).then(function (response) {
      return response.text();
    }).then(function (text) {
      if (/<body[^>]*data-finished/.test(text)) { location.reload(); return; }
      var tag = /<button[^>]*data-action=.done.[^>]*>/.exec(text);
      if (tag && !/\bdisabled\b/.test(tag[0])) {
        doneButton.disabled = false;
        doneNote.textContent = "";
      } else {
        setTimeout(waitForCompass, 3000);
      }
    }).catch(function () { setTimeout(waitForCompass, 3000); });
  }
  function failure(i, result) {
    if (result && result.status === 409) say(i, "Already answered this way.");
    else if (result && result.status === 410) say(i, "This review is closed.");
    else if (result && result.status === 503) say(i, "Not saved just now. Try again.");
    else say(i, "Not saved. Run compass review --serve.");
  }
  function answer(i, verdict) {
    var box = panel(i).querySelector("textarea");
    var note = box.value;
    if (verdict === "changes" && !note.trim()) {
      say(i, "Say what should change, then choose Needs changes.");
      box.focus();
      return;
    }
    post("verdict", { document: Number(i), verdict: verdict, note: note }).then(function (result) {
      if (result.status !== 200) return failure(i, result);
      (result.answer.documents || [Number(i)]).forEach(function (at) {
        if (panel(at)) say(at, words[verdict] + ". You can change it while the review is open.", verdict);
      });
    }).catch(function () { failure(i, null); });
  }
  function open(i) {
    post("open", { document: Number(i) }).then(function (result) {
      say(i, result.status === 200 ? "Opened in your Markdown editor." : "Could not open the editor.");
    }).catch(function () { say(i, "Could not open the editor."); });
  }
  Array.prototype.forEach.call(document.querySelectorAll("[data-action]"), function (button) {
    var i = button.getAttribute("data-document");
    var action = button.getAttribute("data-action");
    button.addEventListener("click", function () {
      if (action === "done") finish();
      else if (action === "open") open(i);
      else answer(i, action === "approve" ? "approved" : "changes");
    });
  });
  if (doneButton.disabled && !document.body.hasAttribute("data-finished")) waitForCompass();
  show(tabs.length ? tabs[0].getAttribute("data-document") : 0);
})();
"""


def configuration(document):
    """`({"root", "file_root"}, None)` when `document` sits below a `.compass`
    vault that names `web` as its `review_editor`, else `(None, reason)`. `root`
    is the folder holding the vault; `file_root` is the vault itself, which the
    request's `file` names are relative to."""
    root = vscode.vault_folder(document)
    if root is None:
        return None, f"no .compass vault contains {document}"
    named = reviewlib.review_editor(root / ".compass")
    if named != NAME:
        return None, "the browser opens reviews only when review_editor names web"
    return {"root": root, "file_root": root / ".compass"}, None


def resolve(request, compass_vault):
    """The document `request` names: its `file` under the vault holding
    `compass_vault`, or None."""
    root = vscode.vault_folder(compass_vault)
    if root is None or not isinstance(request.get("file"), str):
        return None
    return root / ".compass" / request["file"]


def has_focus():
    """The browser never counts as the foreground window."""
    return False


def unconfirmed_fix():
    """One line saying what to do when the review has not been opened."""
    return "reload the review's address in your browser; if it does not answer, start the service with `compass review --serve`"


def open_browser(url):
    """Open `url` in the default browser."""
    webbrowser.open(url)


def deliver(context, request_path):
    """Start the service when none answers, then open the review's address in
    the browser. A service that does not start leaves the request in place for
    the waiter's hint."""
    import reviewserve

    request_path = Path(request_path)
    vault = request_path.parent.parent.parent
    info = reviewserve.start_detached(vault, reviewserve.DEFAULT_PORT)
    if info is None:
        sys.stderr.write("compass review: the review service did not start; run compass review --serve\n")
        return
    review_id = request_path.name[: -len(".request.json")]
    open_browser(f"{reviewserve.service_address(info)}/r/{review_id}/{reviewserve.token_for(info['secret'], review_id)}")


def install(compass_vault, shipped_root=None):
    """The browser needs nothing installed; an empty line says nothing was done."""
    return ""


def installable(compass_vault):
    """The browser is never set up on first use: only `review_editor` names it."""
    return False


def pending_step(compass_vault):
    """The browser needs no step from the human."""
    return None


def prepare(compass_vault):
    """Start the service, as `--editor web` asks; one line saying what was
    done."""
    import reviewserve

    info = reviewserve.start_detached(compass_vault, reviewserve.DEFAULT_PORT)
    if info is None:
        return "failed: the review service did not start; run compass review --serve"
    return f"the review service answers at {reviewserve.service_address(info)}"


def doctor(compass_vault):
    """`(status, detail, fix)` for reviewing in the browser: OK with the service
    address while it answers, OK when no service was ever started (the first
    review starts one), WARN when `serve.json` names a service that does not
    answer or does not hold the project's secret."""
    import reviewserve

    info = reviewserve.read_info(compass_vault)
    if info is None:
        return "OK", "starts with the first review", None
    address = reviewserve.service_address(info)
    if reviewserve.probe_service(info):
        return "OK", f"the review service answers at {address}", None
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


def _tab(position, title, selected):
    return (f'<button type="button" role="tab" id="tab-{position}" aria-controls="panel-{position}" '
            f'aria-selected="{"true" if selected else "false"}" data-document="{position}">'
            f'{html.escape(title)}</button>')


def _panel(position, document, question, selected, finished):
    title = html.escape(document["title"])
    if document["page"]:
        stage = f'<div class="stage"><iframe src="{html.escape(document["page"])}" title="{title}"></iframe></div>'
    else:
        stage = (f'<div class="stage"><div class="decision"><span class="callout">You decide</span>'
                 f'<p class="question">{html.escape(question)}</p>'
                 f'<p class="record">{title}</p></div></div>')
    verdict = document["verdict"] if document["verdict"] in VERDICT_WORDS else None
    marked = f' data-verdict="{verdict}"' if verdict else ""
    off = " disabled" if finished else ""
    return (
        f'<section role="tabpanel" id="panel-{position}" aria-labelledby="tab-{position}" '
        f'data-document="{position}"{"" if selected else " hidden"}>{stage}'
        f'<div class="controls"><label>What should change?'
        f'<textarea rows="2" data-document="{position}"{off}></textarea></label>'
        f'<button type="button" data-action="approve" data-document="{position}"{off}>Approve</button>'
        f'<button type="button" data-action="changes" data-document="{position}"{off}>Needs changes</button>'
        f'<button type="button" data-action="open" data-document="{position}">Open in your Markdown editor</button>'
        f'<p class="state" role="status"{marked}>{html.escape(VERDICT_WORDS.get(verdict, ""))}</p>'
        f'</div></section>')


def bar_html(question, documents, finished=False, working=False):
    """The review bar page. `question` is the review's title, or None;
    `documents` lists, in review order, `{"title", "page", "verdict"}`: the
    document's name, the route of its page or None, and its current verdict
    word or None. `finished` marks a closed review: the bar says "Review
    finished" and Done, Approve and Needs changes are off. `working` switches
    Done off while Compass answers a send. Every text goes through
    `html.escape`."""
    ask = " ".join(question.split()) if isinstance(question, str) and question.strip() else UNTITLED_QUESTION
    tabs = "".join(_tab(i, d["title"], i == 0) for i, d in enumerate(documents))
    panels = "".join(_panel(i, d, ask, i == 0, finished) for i, d in enumerate(documents))
    off = " disabled" if finished or working else ""
    note = ('<p class="finished" role="status">Review finished</p>' if finished else
            '<p class="done-note" role="status">Compass is working on your send.</p>' if working else
            '<p class="done-note" role="status"></p>')
    done = f'<div class="finish"><button type="button" data-action="done"{off}>Done</button>{note}</div>'
    marked = " data-finished" if finished else ""
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{html.escape(ask)}</title><style>{BAR_STYLE}</style></head><body{marked}>'
            f'<header class="top"><div role="tablist" aria-label="Documents of this review">{tabs}</div>{done}</header>'
            f'{panels}<script>{BAR_SCRIPT}</script></body></html>')
