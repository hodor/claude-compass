"""The Compass note service, started by `compass review --serve`.

It serves each HTML page of an open review with the note layer
(`plugin/obsidian/compass-review/notes.js`) added, saves every message the
layer posts into the review files through `reviewlib`, and sends Compass's
replies, status, tour and move proposals to the open page as the files change.
The status is judged from the files and the owning session's turn
(`reviewlib.judge_status`).
The committed page file is read and never written.

One thread serves every connection (`reviewloop.Loop`), and nothing runs while
nothing happens but the timed second look at a status that time alone can
change. A second thread sleeps in the operating system's notice of the
review folder (`dirwatch.FolderWatch`); a changed file is read and sent to the
connections of its review only. `reviewindex.ReviewIndex` holds what every
review is, so the list of reviews waiting on the human is never read from the
files of them all.

Everything listens on 127.0.0.1 only. On Windows the listening socket sets
`SO_EXCLUSIVEADDRUSE` and leaves address reuse off, so a port another program
holds is never shared.

A project keeps one port, so the address of a review holds across restarts. A
start asked for the default port takes the port its `serve.json` names; a
project that has none takes the first free port from the default upward that
`<compass home>/review-ports.json` (`{vault folder: port}`) reserves for no
other project, and a reserved one only when no other is free. A start asked for
another port searches from that one. Every service on the machine writes that
record, each while it holds `review-ports.lock` beside it, and a project's entry
stays until its folder is known to be gone.

A copied project folder brings the `serve.json` of its source, whose service
proves the secret of that file and serves the source. `is_kept_for_another`
tells such a file by the port record and `serve-python.json`, and where they
name no project by asking the service for the newest review of the folder.
`read_own_info` reads such a file as none, so the copy is started with a port
and a secret of its own.

`<vault>/tmp/review/serve.json` is `{"port", "pid", "secret"}`. The secret is
made once per project and kept across restarts. A review's token is
`token_for(secret, review id)`, the lowercase hex HMAC-SHA256 of the id, and the
same for every document of the review. `<vault>/tmp/review/serve.lock` is held
while a start decides whether a service already runs and binds a port, so
concurrent starts leave one service.

A page holds what an agent wrote and runs its scripts, so it is served with
`Content-Security-Policy: sandbox` (`web.PAGE_SANDBOX`, never
`allow-same-origin`): its origin is its own, and the Origin check refuses every
post it makes. The review bar makes the note layer's calls for it
(`web.RELAY_SCRIPT`), hearing a frame only when its message carries the key
`make_channel_key` gave the bar and the page.

Routes (`<i>` is the 0-based position of a listed `.html` document):

    GET  /r/<id>/<i>/<token>           the page, the layer, its saved state and
                                       the script that connects them; the state
                                       block's `page` is the lowercase hex
                                       SHA-256 of the page file served and `view`
                                       the name of this load. Each GET
                                       is a new page session; the first one of a
                                       review writes `<id>.seen`.
    POST /r/<id>/<i>/<token>/message   one message of the layer (notes, draft,
                                       send, tour, move-accepted and answer,
                                       `{"id", "choice", "text"}`, stored whole under
                                       `answers` in the notes file; an answer
                                       whose id the page holds no field for, or
                                       whose choice no field of the page offers,
                                       is answered 400), saved through
                                       `reviewlib` and answered
                                       `{"type": "saved", "rev"}` once the file is
                                       written and read back. `view` names the
                                       page load, whose own note ids the file
                                       holds in `page_ids`; `loaded` lists the ids
                                       it was loaded with. `changed` of a save of
                                       notes maps the id of a note to the fields the
                                       person changed on the page. A draft, a send and
                                       a move carry in `of` the notes they name as
                                       the page last posted them, for a note no
                                       save of the page stored. A draft with no text
                                       lists in `clears` the texts it was written
                                       for, and clears no other one but the page's
                                       own.
    GET  /r/<id>/<i>/<token>/events[?page=<hash>&view=<view>]
                                       a server-sent event stream of the layer's
                                       host messages (`replies`, `status`,
                                       `tour`, `move-proposal`), sent as the
                                       review's files or the status judged from
                                       them change. With `page`, the hash the
                                       open page was served with: once the page
                                       file's hash differs and Compass is not
                                       answering a send, the stream sends
                                       `{"type": "page-changed"}` in place of
                                       those messages and ends; the page loads
                                       again once its last post is saved (a page
                                       whose last post failed stays as it is) and
                                       boots from the saved state, the words
                                       typed in a note or an answer included.
    GET  /r/<id>/<token>/waiting?after=<n>
                                       `{"items": [[<id>, <title>]], "count"}`:
                                       the reviews waiting on the human after the
                                       first `<n>`, and how many wait
    GET  /r/<id>/<token>?go=<other>    303 to the bar of `<other>`, an open
                                       review or the next version of `<id>`; any
                                       other `<other>` is answered with a 303 back
                                       to the bar of `<id>`. Every
                                       link and move from one bar to another
                                       takes this route, so a bar holds no token
                                       but its own. Only a browser's navigation
                                       of a window or a frame is answered
                                       (`Sec-Fetch-Mode: navigate` with
                                       `Sec-Fetch-Dest: document` or `iframe`);
                                       every other request is answered 403 (one
                                       of a browser that sends no such headers
                                       too), so a program that holds one review's
                                       token gets no other review's by asking
                                       here. A local
                                       program that writes those headers itself
                                       runs as the user, which no token stops.
    GET  /r/<id>/<token>               the review bar (`review_surfaces.web`): one
                                       tab per listed document with Approve,
                                       Needs changes and a control that opens the
                                       record in the editor `markdown_editor`
                                       names. The first load of a review writes
                                       `<id>.seen`. The bar of a closed review
                                       whose human asked for changes says that
                                       Compass is preparing the next version,
                                       and once a later request lists a document
                                       asked to change it says the next version
                                       is ready and links its bar
                                       (`reviewlib.next_version`); the page polls
                                       this route and moves there.
    POST /r/<id>/<token>/verdict       `{"document", "verdict", "note"}`: the
                                       answer is written as the review files of
                                       `reviewlib.answer_document` say and answered
                                       `{"type": "answered", "verdict",
                                       "documents"}`. A verdict the document
                                       already holds is answered 409.
    POST /r/<id>/<token>/done          `{}`: `reviewlib.finish` approves every
                                       document not yet approved and closes the
                                       review; answered `{"type": "finished",
                                       "documents"}`. Answered 409 while Compass
                                       works on a send and 410 when the review is
                                       closed. A stream open on the review's page
                                       gets the frame `{"type": "finished"}` and
                                       ends.
    POST /r/<id>/<token>/close         `{}`: closes a page to read (`reviewlib.close`,
                                       which writes `<id>.closed`); answered
                                       `{"type": "closed"}`. A review that is not a
                                       page to read is answered 409, a closed one
                                       410.
    POST /r/<id>/<token>/open          `{"document"}`: the record of that listed
                                       position opens through `launch_editor` and
                                       is answered `{"type": "opened", "editor":
                                       <name of the editor>}`. When launches are
                                       turned off in the service
                                       (`launchguard`) nothing starts and it
                                       is answered 503 `{"type": "blocked",
                                       "error"}`; a launch that fails is answered
                                       502 with its reason. A document is named by
                                       its position.
    GET  /r/<id>/<token>/record?document=<i>
                                       the Markdown record of the listed position
                                       `<i>` (a page position names the `.md`
                                       beside it): `{"type": "record",
                                       "document", "text", "hash"}`, the hash being
                                       the lowercase hex SHA-256 of the bytes on
                                       disk and the text those bytes decoded as
                                       UTF-8 with the line ends kept.
    POST /r/<id>/<token>/record        `{"document", "text", "base"}`: while
                                       the review's answer lock is held, the record
                                       is replaced whole by `text` (UTF-8, line
                                       ends untouched) only when its bytes on disk
                                       still have the hash `base`, then read back
                                       and answered `{"type": "saved", "document",
                                       "hash"}` with the hash of the bytes read.
                                       A stale `base` and a review whose Compass
                                       works on a send are answered 409; an empty
                                       `text` (or one of only spaces) and a `text` or `base` that is not a
                                       string are answered 400; a refusal writes
                                       nothing.
    GET  /r/<id>/<i>/<token>/files/<relative path>
                                       a file inside the folder of the listed page
                                       at `<i>`, after `..` and symlinks are
                                       resolved, of a type `reviewfiles.TYPES`
                                       holds; nothing inside the review folder.
                                       Streamed, with its Content-Type, `nosniff`,
                                       an ETag (304 on If-None-Match),
                                       `Cache-Control: no-cache` and one byte range
                                       (206, or 416 past the end). Everything else
                                       is 404, save that a navigation to
                                       `files/` itself is answered 303 to the
                                       page, which keeps its fragment. A font or
                                       a `.json` file says
                                       `Access-Control-Allow-Origin: null`, for
                                       the page's own origin. A script in the served
                                       page adds a `<base href>` naming this
                                       route, so its relative addresses reach
                                       it; a page that sets a `<base href>` of
                                       its own keeps it.
    GET  /ping[?nonce=<n>]             `{"service"}`, and with a nonce of 16 to
                                       128 letters and digits `"proof"`, the
                                       `ping_proof` of it, which only a holder of
                                       the secret can make, and `"challenge"`, a
                                       one-time value for one call.
    GET  /r/<id>/<token>/live?page=<page id>[&seen=<version>&at=<mark>]
                                       the request a review bar keeps open while its
                                       page is shown (`<page id>` is 8 to 40 letters
                                       and digits the page made up). It is answered
                                       when there is news: `{"move": <`go` address of
                                       a bar>}` when a move is waiting for that page;
                                       `{"move": null, "changed": <mark>}` when the
                                       bar's state differs from the mark `at` it was
                                       drawn with; `{"move": null, "waiting":
                                       {"seen", "reset", "add": [[<id>, <title>]],
                                       "remove": [<id>]}}` when
                                       the other reviews waiting on the human differ
                                       from version `seen` of that list. A page whose
                                       request is open, or ended within
                                       `LIVE_SECONDS`, is live. The route does not
                                       need the review's request file, so a page
                                       whose review was withdrawn stays live.
    POST /arrive                       `{"review"}`: the review `review`
                                       opened. A live page whose review is closed or
                                       lists a document the new review lists (for a
                                       page to read, see `Service.leaves_for`) is given
                                       its own `go` address of the new review in the
                                       answer to its `live` request, once. Answered `{"moved": <pages
                                       that took the address within
                                       `MOVE_WAIT_SECONDS`>, "here": <live pages
                                       already showing the review>}`.
    POST /state                        `{"review"}`: the live parts of the
                                       review `review` the service holds, answered
                                       `{"review", "live": {"agent", "connection",
                                       "page", "tab"}, "tabs": <bars showing the
                                       review that polled within `LIVE_SECONDS`>,
                                       "pages": <page sessions held for it>}`. A part
                                       the service cannot know reads `unknown`.
                                       Answered 404 for an unknown review and 400
                                       when `review` is not a string.
    POST /command                      `{"args"}`: the words of a `compass review --reply`
                                       or `--progress`, carried out here for the command
                                       line (`reviewpost`).
                                       Answered `<exit code>\n<line for stderr>` with the
                                       proof of the answer.
    GET /static/<digest>.<js|css>      a script or style of the review bar, kept by the
                                       browser (`ETag`, `immutable`).
    POST /stop                         `{}` ends the service.

`/arrive`, `/state`, `/command` and `/stop` are the command line's own calls.
The secret never crosses the socket: each call carries the `challenge` of a
`/ping` in `X-Compass-Challenge` and `reviewpost.prove_call` of its name, the
service's port, that challenge and its body in `X-Compass-Proof`. A challenge
opens one call within `CHALLENGE_SECONDS` on the service that handed it out, so
a recorded call opens nothing. A call without such a proof is answered 403.

A review that is a page to read (`reviewlib.is_read_only`) is served without the note
layer: its pages carry the review state list, the character and one script that draws the
character with the words "To read: nothing to answer", and its bar is the read-only bar of
`review_surfaces.web`. Every write to it (a verdict, Finish review, a note message, a record
save) is answered 409 and writes nothing.

A token opens only an address whose review name has the shape of an id.
A request whose Host is not this service's address (`127.0.0.1:<port>` or
`localhost:<port>`), a POST whose Origin is not this service's origin (the
same two names over `http://`), and a missing or wrong token are answered 403. A closed
review's bar and pages are served read-only, the bar saying "Review finished"
and the page's state block carrying `finished: true`; every write to a closed
review and its stream are answered 410. A withdrawn review, an unknown id and
an index that is no `.html` document are answered 404, and an index that is not
a number 400. A verdict or open body that is not a JSON object of its own keys,
names a document that is not a whole number, or gives a verdict that is not
`approved` or `changes` is answered 400, and a `changes` with no note too; a
position past the last document is answered 404. Every answer carries
`Referrer-Policy: no-referrer` (the addresses hold tokens) and
`X-Content-Type-Options: nosniff`, every answer `Cache-Control: no-store` (a
`/static` file is kept by the browser, a page's file is `no-cache`), and only a
page's font or data file a CORS header. A bar and a page are framed by the service's own pages alone
(`Content-Security-Policy: frame-ancestors 'self'`, `X-Frame-Options:
SAMEORIGIN`).

A service started by the command line watches the folders of its own code files
(`list_code_files`) and, once one of them differs from what it loaded, no ordinary request is
in flight and the new code imports, starts `compass review --serve` on the same
port and leaves; the secret in `serve.json` carries over, so open pages keep
working.
"""

import collections
import contextlib
import copy
import hashlib
import hmac
import itertools
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from functools import partial
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

import dirwatch
import proctree
import launchguard
import reviewfiles
import reviewindex
import reviewlib
import reviewloop
import reviewmachine
import reviewpost
from commands import usage
from review_surfaces import obsidian, vscode, web

DEFAULT_PORT = 8770
# Names the first port a start tries in place of DEFAULT_PORT, so a test run
# keeps its services clear of a review service already running on the machine.
PORT_VARIABLE = "COMPASS_REVIEW_PORT"
IDLE_SECONDS = 3600
SERVICE_NAME = "compass-review"
HOST = "127.0.0.1"
PORT_TRIES = 200
MAX_BODY = 4 * 1024 * 1024
BAR_BODY = 1024 * 1024
STOP_BODY = 4096
# The longest a client may take to send its request.
REQUEST_SECONDS = 15
# The pause after the last page leaves before the unused memory is given back.
TRIM_SECONDS = 2
# The longest the loop reads review files before it serves its sockets again.
BUILD_SECONDS = 0.01
# The pause between tries to watch a removed folder of an open page.
REWATCH_SECONDS = 1
# A changed file of a page folder is gathered with those after it until none changes for this long,
# so a page is read once it is whole; never longer than the second figure.
SETTLE_SECONDS = 0.02
SETTLE_LIMIT_SECONDS = 0.5
PAGE_WAIT_SECONDS = 0.5
# How many loads of one page the service remembers; an older one that is still open is known by the
# notes file alone.
VIEWS_HELD = 16
# How often a page that is served looks at a notes file it cannot read before it says so.
SHOWN_TRIES = 5
# The first and the longest pause before an open stream reads again what was held from it.
HELD_READ_SECONDS = 0.02
HELD_READ_LIMIT_SECONDS = 1.0
LOCK_SECONDS = 30
# How long a started service whose process runs has to answer: a virus scan of a new program and a
# machine at full load hold a first start for tens of seconds.
DETACH_SECONDS = 35
STOP_SECONDS = 8
# How long a `/stop` that is sent waits for its answer.
STOP_ANSWER_SECONDS = 10
# What `wait_for_service` finds.
PROVED, SILENT, ABSENT = "proved", "silent", "absent"
PROBE_SECONDS = 3
# The pause before a service that does not know a review is asked for it again.
ASK_AGAIN_SECONDS = 0.2
# The shortest ping of a wait whose pings end with it.
SHORT_PING_SECONDS = 1.0
CHALLENGE_SECONDS = 30
LIVE_SECONDS = 3
# A `live` request is held until there is news; a number of seconds bounds it.
HOLD_SECONDS = None
MOVE_WAIT_SECONDS = 3
VIEWER_KEEP_SECONDS = 120
SECRET_MIN = 32
# The pause before a restart that waits for requests in flight is tried again.
CODE_TICK_SECONDS = 1.0
# A save or an update writes a file in steps, so the code is restarted onto once no watched file
# changes for this long.
CODE_SETTLE_SECONDS = 0.25
CODE_WATCH_JOIN_SECONDS = 10
IMPORT_CHECK_SECONDS = 30
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
INFO_NAME = "serve.json"
# `{vault, port, pid, secret}` of the last Python service of a project, beside the review folder.
# The machine's service writes over `serve.json` and never over this file.
PYTHON_INFO_NAME = reviewfiles.SECRET_NAME
# Beside the review folder, so a line written to it wakes no watch of the reviews.
LOG_NAME = "review-service.log"
# The size a log may reach before it is moved to `<LOG_NAME>.1`, over the one moved before it.
LOG_BYTES = 256 * 1024
PORTS_NAME = "review-ports.json"
PORTS_LOCK_NAME = "review-ports.lock"
# The longest a write of the port record waits for the writes before it.
PORTS_LOCK_SECONDS = 5
# The longest a read or a write of the port record waits while Windows refuses it
# because another process has the file open.
PORTS_BUSY_SECONDS = 1.0
# What `GetDriveTypeW` answers for a disk fixed in the machine.
DRIVE_FIXED = 3
# How long a start waits for its project's own port, which the closing
# connections of the service before it can hold for a moment.
HELD_PORT_SECONDS = 2.0
LOCK_NAME = "serve.lock"
LAYER_FILE = Path(__file__).resolve().parents[1] / "obsidian" / "compass-review" / "notes.js"
WIDGETS_FILE = LAYER_FILE.with_name("widgets") / "index.js"
CHARACTER_FILE = LAYER_FILE.with_name("character.js")
MACHINE_FILE = reviewlib.MACHINE_FILE
COMPASS_SCRIPT = Path(__file__).resolve().parent / "compass"
MARKDOWN_EDITORS = ("obsidian", "vscode", "cursor", "system")
LAUNCHES_OFF = "launches are off in this service; stop it with compass review --serve --stop, then open the review again"
_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
_TOKEN = re.compile(r"[0-9a-f]{64}")
_PAGE = re.compile(r"[A-Za-z0-9]{8,40}")
_LENGTH = re.compile(r"[0-9]{1,15}")
_NONCE = re.compile(r"[A-Za-z0-9]{16,128}")
CROSS_ORIGIN_READS = (".json", ".woff2")

HOST_SCRIPT = r"""
(function () {
  if (!window.CompassNotes) return;
  // The page runs in an origin of its own and calls nothing on the service: the review bar around it
  // hears its messages, makes the calls and hands back what they answer.
  var bar = window.parent && window.parent !== window ? window.parent : null;
  var listeners = [];
  var draftRev = 0;
  // Whether the page has started its change tour.
  var toured = false;
  var notice = null;
  function showNotice(show, words) {
    var text = words || "not saved: run compass review --serve";
    if (show && notice) notice.textContent = text;
    else if (show) {
      notice = document.createElement("div");
      notice.setAttribute("role", "alert");
      notice.textContent = text;
      notice.style.cssText = "position:fixed;left:50%;top:8px;transform:translateX(-50%);z-index:2147483647;" +
        "padding:6px 12px;border-radius:6px;background:#3a1d1d;color:#f3d6d6;font:13px system-ui,sans-serif";
      document.body.appendChild(notice);
    } else if (notice) {
      notice.remove();
      notice = null;
    }
  }
  function deliver(message) {
    if (message.type === "saved" && typeof message.rev === "number") confirmCopies(message.rev);
    for (var i = 0; i < listeners.length; i++) listeners[i](message);
  }
  var state = {};
  try {
    state = JSON.parse(document.getElementById("compass-notes-state").textContent) || {};
  } catch (e) {
    state = {};
  }
  var served = typeof state.page === "string" && /^[0-9a-f]{64}$/.test(state.page) ? state.page : "";
  // The name of this load of the page, which each message carries. A message about notes says which
  // ids the page was loaded with. A save of notes says what the person changed (`nameChanges`), and a
  // message that names notes takes along their copies as last posted, so the service knows a note the
  // page made though no save of it arrived.
  var view = typeof state.view === "string" ? state.view : "";
  var loaded = ((state.saved && state.saved.notes) || []).map(function (note) { return note && note.id; });
  var posted = [];
  // The copies of each note that may be the one stored: first the last one known to be, null while
  // none is, then those posted since. `NOT_THEIRS` holds the fields that say nothing of what the person
  // changed: the messages are merged one by one, and Compass alone proposes a move.
  var NOT_THEIRS = ["id", "messages", "removed", "proposal"];
  var copies = {};
  ((state.saved && state.saved.notes) || []).forEach(function (note) {
    if (note && note.id) copies[note.id] = [{ rev: null, note: note }];
  });
  // The value of a field as the person sees it. The page works out `slide_id` and `spot` at each save.
  function valueOf(note, field) {
    var value = note[field];
    if (field === "anchor" && value) value = Object.assign({}, value, { slide_id: undefined, spot: undefined });
    return JSON.stringify(value || null);
  }
  // For each posted note that is known to be stored, the names of the fields the person changed since:
  // those that differ from any copy that may be the one stored.
  function nameChanges(notes, rev) {
    var changed = {};
    notes.forEach(function (note) {
      var held = copies[note.id] = copies[note.id] || [null];
      if (held[0]) {
        changed[note.id] = Object.keys(note).filter(function (field) {
          return NOT_THEIRS.indexOf(field) < 0 && held.some(function (copy) {
            return valueOf(copy.note, field) !== valueOf(note, field);
          });
        });
      }
      held.push({ rev: rev, note: JSON.parse(JSON.stringify(note)) });
    });
    return changed;
  }
  function confirmCopies(rev) {
    Object.keys(copies).forEach(function (id) {
      var at = copies[id].map(function (copy) { return copy && copy.rev; }).lastIndexOf(rev);
      if (at > 0) copies[id] = copies[id].slice(at);
    });
  }
  // The draft of each note the page was loaded with, and the last one typed on it.
  var taken = Object.assign({}, state.saved && state.saved.drafts);
  if (state.saved && state.saved.draft_note) taken[state.saved.draft_note] = state.saved.draft;
  var typed = {};
  // An emptied draft names the texts it was written for, so it clears no text of another page.
  function nameDraft(message, named) {
    if (message.text) typed[message.note] = message.text;
    else named.clears = [taken[message.note], typed[message.note]].filter(Boolean);
    return named;
  }
  function nameNotes(message) {
    if (message.type === "notes") posted = message.notes || [];
    var ids = message.type === "send" ? message.notes || []
      : message.type === "draft" || message.type === "move-accepted" ? [message.note] : null;
    if (message.type === "notes") return { view: view, loaded: loaded, changed: nameChanges(posted, message.rev) };
    if (!ids) return { view: view };
    var named = { view: view, loaded: loaded, of: posted.filter(function (note) { return ids.indexOf(note.id) >= 0; }) };
    return message.type === "draft" ? nameDraft(message, named) : named;
  }
  var channel = typeof state.channel === "string" ? state.channel : "";
  var instance = Date.now().toString(36) + Math.random().toString(36).slice(2);
  // A message posted to a bar that does not listen yet is lost, so what the layer posts waits here
  // until the bar says it relays. A bar that never says so fails the sends and shows the notice.
  var relayed = false;
  var held = [];
  function tellBar(message) {
    if (bar) bar.postMessage(message, "*");
  }
  function failSend(message, error) {
    if (message && message.type === "send") deliver({ type: "send-failed", n: message.n, error: error });
  }
  function relayBegan() {
    relayed = true;
    showNotice(false);
    held.splice(0).forEach(tellBar);
  }
  function giveUp() {
    if (relayed) return;
    showNotice(true, "not saved: reload this tab");
    held = held.filter(function (waiting) {
      failSend(waiting.message, "the review bar does not answer");
      return waiting.message.type !== "send";
    });
  }
  function announce() {
    tellBar({ type: "compass-ready", channel: channel, instance: instance, page: served, view: view,
      finished: state.finished === true, toured: toured });
  }
  var host = {
    post: function (message) {
      if (message && message.type === "tour-hand") {
        tellBar({ type: "compass-tour", document: message.position, order: message.order });
        return;
      }
      if (message && message.type === "questions") {
        tellBar({ type: "compass-questions", total: message.total, open: message.open,
          ids: message.ids, first: message.first });
        return;
      }
      var body = message;
      if (message && message.type === "tour") toured = true;
      if (message && message.type === "tour" && served) body = Object.assign({}, message, { page: served });
      if (message && message.type === "draft") {
        draftRev = Number.isInteger(message.rev) ? message.rev : draftRev + 1;
        body = Object.assign({}, message, { rev: draftRev });
      }
      if (!bar) {
        showNotice(true);
        failSend(message, "the page is outside its review bar");
        return;
      }
      if (view && body) body = Object.assign({}, body, nameNotes(body));
      // The message crosses as its JSON text would read, the form the service takes.
      var carried = { type: "compass-post", channel: channel, message: JSON.parse(JSON.stringify(body)) };
      if (relayed) tellBar(carried); else held.push(carried);
      if (body && body.type === "send" && endTyping) endTyping();
    },
    listen: function (handler) {
      listeners.push(handler);
    }
  };
  var endTyping = null;
  var layer = CompassNotes.boot(host);
  if (!bar) return;
  if (CompassNotes.watchTyping) endTyping = CompassNotes.watchTyping(document, function (on) {
    tellBar({ type: "compass-typing", channel: channel, on: on });
  });
  // A page inside the review bar asks the bar to load its new copy out of sight and swap it in; one
  // the bar does not answer reloads itself.
  function reloadPage() {
    var answered = false;
    window.addEventListener("message", function (event) {
      if (event.source === window.parent && event.data && event.data.type === "compass-reload-ack") answered = true;
    });
    window.parent.postMessage({ type: "compass-reload" }, "*");
    setTimeout(function () { if (!answered) location.reload(); }, 500);
  }
  // While the bar decides whether this copy of the page goes, it takes no input, which would go with it.
  var leaving = null;
  function setLeaving(on) {
    clearTimeout(leaving);
    leaving = on ? setTimeout(function () { leaving = null; }, 1000) : null;
  }
  ["keydown", "beforeinput", "paste", "drop", "pointerdown", "mousedown", "click"].forEach(function (type) {
    window.addEventListener(type, function (event) {
      if (leaving === null) return;
      event.preventDefault();
      event.stopImmediatePropagation();
    }, true);
  });
  window.addEventListener("message", function (event) {
    var data = event.data;
    if (event.source !== window.parent || !data || typeof data.type !== "string") return;
    if (data.type === "compass-tour-at") deliver({ type: "tour-at", order: data.order });
    else if (data.type === "compass-answered") deliver({ type: "answer-state", state: "saved_waiting", local: true });
    else if (data.type === "compass-field") deliver({ type: "field-go", field: data.field, focus: data.focus === true });
    else if (data.type === "compass-question-go") deliver({ type: "question-go", id: data.id });
    else if (data.type === "compass-hello") announce();
    else if (data.type === "compass-relay") relayBegan();
    else if (data.type === "compass-notice") showNotice(data.show === true, typeof data.words === "string" ? data.words : "");
    else if (data.type === "compass-leave") {
      setLeaving(true);
      tellBar({ type: "compass-left", channel: channel, field: layer && layer.heldField ? layer.heldField() : null });
    } else if (data.type === "compass-stay") setLeaving(false);
    else if (data.type === "compass-reload-now") {
      deliver({ type: "page", state: "reloading" });
      reloadPage();
    } else if (data.type === "page-changed") deliver({ type: "page", state: "stale" });
    else if (data.type.indexOf("compass-") !== 0) deliver(data);
  });
  window.addEventListener("pagehide", function () { tellBar({ type: "compass-bye", channel: channel }); });
  announce();
  setTimeout(giveUp, 5000);
})();
"""


def token_for(secret, review_id):
    """The review's token: the hex HMAC-SHA256 of its id under the secret."""
    return hmac.new(secret.encode("utf-8"), review_id.encode("utf-8"), hashlib.sha256).hexdigest()


def ping_proof(secret, nonce):
    """What a service answers `/ping?nonce=<nonce>` with: an HMAC of the secret
    over a message holding the caller's nonce, so a recorded proof answers no
    later probe. The message holds a NUL, which no review id can hold, so it is
    never a review token."""
    return hmac.new(secret.encode("utf-8"), b"ping\x00compass-review\x00" + nonce.encode("ascii"),
                    hashlib.sha256).hexdigest()


def compute_fixed_proof(secret):
    """The proof of a service that takes no nonce: the one value with which an
    older release answers every `/ping`."""
    return hmac.new(secret.encode("utf-8"), b"ping\x00compass-review", hashlib.sha256).hexdigest()


def make_channel_key(secret, review_id, index):
    """The key the bar's frame of page `index` and the page served in it share:
    the bar hears a frame's message only when it carries this key, so a frame
    taken to another address is not heard."""
    return token_for(secret, f"channel\x00{review_id}\x00{index}")


def info_path(compass_vault):
    return reviewlib.review_dir(compass_vault) / INFO_NAME


def build_python_info_path(compass_vault):
    return reviewlib.review_dir(compass_vault).parent / PYTHON_INFO_NAME


def read_info(compass_vault, waits=False):
    """The whole `serve.json` of the project, or None when it is absent or not
    a port, a pid and a secret. With `waits`, one that another process holds
    open is read again until it is free, as `read_released_json` does."""
    try:
        body = (reviewlib.read_released_json if waits else reviewlib.read_json)(info_path(compass_vault))
    except PermissionError:
        return None
    if body is None:
        return None
    port, pid, secret = body.get("port"), body.get("pid"), body.get("secret")
    if (type(port) is int and 0 < port < 65536 and type(pid) is int and isinstance(secret, str)
            and len(secret) >= SECRET_MIN):
        return {"port": port, "pid": pid, "secret": secret}
    return None


def is_kept_for_another(compass_vault, info):
    """Whether `info`, the `serve.json` of the project of `compass_vault`, came
    with a copy of another project's folder: the files say so
    (`find_named_owner`), or they do not say whose the service is and it does not
    know the project's newest review (`lacks_newest_review`)."""
    is_own = find_named_owner(compass_vault, info)
    return lacks_newest_review(compass_vault, info) if is_own is None else not is_own


def find_named_owner(compass_vault, info):
    """Whose service `info`, the `serve.json` of the project of `compass_vault`,
    names, as the port record and the project's `serve-python.json` say: True
    when one of them names this project for its port, False when they name
    another project that still exists and whose `serve.json`, when it can be
    read, holds the same secret, None when neither holds. A service that writes
    no record can have taken a port recorded for a project with another secret.
    A folder that is gone is a project that was moved or deleted, so its entry
    says nothing; one whose path is not local is not tested and counts as
    existing."""
    try:
        ports = read_ports(ports_path())
    except (OSError, ValueError, RuntimeError):
        ports = {}
    named = [vault for vault, port in ports.items() if type(port) is int and port == info["port"]]
    python = reviewlib.read_json(build_python_info_path(compass_vault)) or {}
    if (python.get("port"), python.get("secret")) == (info["port"], info["secret"]) and isinstance(
            python.get("vault"), str):
        named.append(python["vault"])
    mine = str(Path(compass_vault).resolve())
    if mine in named:
        return True
    is_another = False
    for vault in named:
        if not is_local_path(vault):
            is_another = True
            continue
        with contextlib.suppress(OSError, ValueError):
            # One folder can be written in two ways, as on a disk that ignores letter case.
            if os.path.samefile(vault, mine):
                return True
            theirs = read_info(Path(vault))
            is_another = is_another or theirs is None or theirs["secret"] == info["secret"]
    return False if is_another else None


def lacks_newest_review(compass_vault, info):
    """Whether the live service `info` names proves the secret and does not know
    the newest review of `compass_vault`, so it serves another folder. False
    while the project has no review, and when the service gives no such answer.
    A review that both folders hold, as before the first send of a copy, does not
    tell them apart."""
    path = find_newest_request(compass_vault)
    # A closed port is refused only after about two seconds on Windows.
    if path is None or not reviewpost.is_alive(info["pid"]) or not reviewmachine._is_taken(info["port"]):
        return False
    # The question carries a review's token, so it goes to a service that hands out a challenge with its
    # proof, or to one of an older release: any program can repeat the fixed proof, so its process counts too.
    answered, challenge = ping_service(info)
    if answered and challenge is None and reviewmachine.runs_service_program(info["pid"]):
        challenge = ping_service(info, takes_fixed=True)[1] == "" and "fixed"
    if not challenge:
        return False
    review_id = path.name[: -len(".request.json")]
    if ask_page_status(info, review_id) != 404:
        return False
    # A service that met the request file held open by another program answers 404 too.
    time.sleep(ASK_AGAIN_SECONDS)
    try:
        return ask_page_status(info, review_id) == 404 and is_request_of(path)
    except PermissionError:
        return False


def find_newest_request(compass_vault):
    """The request file written last in the vault, or None when it has none or
    that one stays held by another program: an older review can be one that both
    folders hold."""
    found = []
    for path in reviewlib.review_dir(compass_vault).glob("*.request.json"):
        with contextlib.suppress(OSError):
            found.append((path.stat().st_mtime_ns, path))
    for _, path in sorted(found, reverse=True):
        try:
            if is_request_of(path):
                return path
        except PermissionError:
            break
    return None


def is_request_of(path):
    """Whether the request file at `path` holds the review its name gives;
    PermissionError when another program keeps it held."""
    named = path.name[: -len(".request.json")]
    return bool(_ID.fullmatch(named)) and (reviewlib.read_released_json(path) or {}).get("id") == named


def ask_page_status(info, review_id):
    """The status the service `info` names answers to the event stream of a page
    of the review whose index is no number, or None with no answer. Every
    service looks for the review first: 404 when its project has no such review,
    else 410 for one that is over and 400 for the index. Nothing is written, and
    the review is not marked as seen."""
    import http.client

    connection = http.client.HTTPConnection(HOST, info["port"], timeout=PROBE_SECONDS)
    try:
        connection.request("GET", f"/r/{review_id}/x/{token_for(info['secret'], review_id)}/events")
        return connection.getresponse().status
    except (OSError, http.client.HTTPException):
        return None
    finally:
        connection.close()


def read_own_info(compass_vault, waits=False):
    """`read_info`, and None too for a `serve.json` that names the service of
    another project (`is_kept_for_another`)."""
    info = read_info(compass_vault, waits)
    return None if info is None or is_kept_for_another(compass_vault, info) else info


def drop_copied_info(compass_vault):
    """Remove a `serve.json` that names the service of another project, so the
    machine's service, which keeps the port and the secret it finds there, gives
    the project its own. OSError when it cannot be removed."""
    info = read_info(compass_vault, waits=True)
    if info is None or not is_kept_for_another(compass_vault, info):
        return
    # Another client can have removed it meanwhile, and a service written its own.
    with hold_start_lock(compass_vault):
        if read_info(compass_vault, waits=True) == info:
            retry_while_open(lambda: info_path(compass_vault).unlink(missing_ok=True))


def write_info(compass_vault, info):
    path = info_path(compass_vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        temporary.write_text(json.dumps(info, indent=2), encoding="utf-8")
        retry_while_open(lambda: os.replace(temporary, path))
    finally:
        temporary.unlink(missing_ok=True)


def ports_path():
    """The record of the port each project on this machine keeps."""
    return Path(os.environ.get("COMPASS_HOME", "").strip() or Path.home() / ".compass") / PORTS_NAME


def retry_while_open(action):
    """The result of `action`, run again for `PORTS_BUSY_SECONDS` while it meets
    a PermissionError: Windows refuses to move a file over one that is open, and
    to open one that is being replaced."""
    deadline = time.monotonic() + PORTS_BUSY_SECONDS
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.01)


def read_ports(target):
    """The whole object of the port record `target`, `{}` when there is none.
    OSError when it cannot be read, ValueError when it holds no JSON object."""
    try:
        text = retry_while_open(lambda: target.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    body = json.loads(text)
    if not isinstance(body, dict):
        raise ValueError(f"{target.name} holds no JSON object")
    return body


def write_ports(target, held):
    """Replace the port record whole, so a reader meets the old record or the
    new one."""
    draft = target.with_name(f"{target.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        draft.write_text(json.dumps(held, indent=2), encoding="utf-8")
        retry_while_open(lambda: os.replace(draft, target))
    finally:
        draft.unlink(missing_ok=True)


def stamp_file(path):
    """What changes when the file at `path` is replaced or rewritten, or None
    when there is no file to read."""
    try:
        found = os.stat(path)
    except OSError:
        return None
    return found.st_ino, found.st_mtime_ns, found.st_size


def is_local_path(path):
    """Whether testing `path` on disk stays on this machine: on Windows a path
    on a fixed disk, elsewhere any path not written as `//server/share`."""
    text = os.fspath(path)
    if text.startswith(("\\\\", "//")):
        return False
    if sys.platform != "win32":
        return True
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(os.path.splitdrive(text)[0] + "\\") == DRIVE_FIXED


def is_known_gone(compass_vault):
    """Whether the project of the vault folder `compass_vault` is deleted or
    moved: the vault is absent while the folder that held the project is there.
    A path that is not local is never tested, and one that cannot be tested is
    not known to be gone."""
    path = Path(compass_vault)
    if not is_local_path(path):
        return False
    try:
        path.stat()
    except FileNotFoundError:
        return os.path.isdir(path.parent.parent)
    except (OSError, ValueError):
        return False
    return False


def read_reserved_ports():
    """`{vault folder: port}` of the projects that keep a port, a project known
    to be gone left out. A record that cannot be read reserves nothing."""
    try:
        body = read_ports(ports_path())
    except (OSError, ValueError):
        return {}
    return {vault: port for vault, port in body.items()
            if type(port) is int and not is_known_gone(vault)}


def reserve_port(compass_vault, port):
    """Record that the project of `compass_vault` keeps `port`, and drop the
    projects known to be gone. Every other entry stays. A project is tested for
    before the lock is taken and dropped only when the record was not written
    since, so an entry written meanwhile stays. A record that holds no JSON
    object is kept beside the new one as `.unreadable`. A record that cannot be
    written costs only the reservation."""
    mine = str(Path(compass_vault).resolve())
    target = ports_path()
    with contextlib.suppress(OSError):
        stamp = stamp_file(target)
        try:
            seen = read_ports(target)
        except ValueError:
            seen = {}
        # Tested before the lock is taken, so no other service waits on a disk.
        gone = [vault for vault in seen if vault != mine and is_known_gone(vault)]
        with hold_file_lock(target.with_name(PORTS_LOCK_NAME), PORTS_LOCK_SECONDS):
            try:
                held = read_ports(target)
            except ValueError:
                aside = target.with_name(f"{target.name}.{time.time_ns()}.unreadable")
                retry_while_open(lambda: os.replace(target, aside))
                held = {}
            for vault in gone if stamp_file(target) == stamp else ():
                held.pop(vault, None)
            held[mine] = port
            write_ports(target, held)


def mask_inert(text):
    """`text` with every comment and every script, style, textarea and title
    element blanked to spaces of the same length, so a tag named inside one is
    not found."""
    def blank(found):
        return re.sub(r"[^\n]", " ", found.group(0))

    return re.sub(r"<!--[\s\S]*?(?:-->|\Z)|<(script|style|textarea|title)\b[^>]*>[\s\S]*?(?:</\1\s*>|\Z)",
                  blank, text, flags=re.IGNORECASE)


def json_for_script(value):
    """JSON that sits inside a script element: no `<`, `>` or `&` is left raw, so
    the text can neither end the element nor open a comment."""
    text = json.dumps(value, ensure_ascii=True)
    return re.sub(r"[<>&]", lambda found: f"\\u{ord(found.group(0)):04x}", text)


def script_safe(source):
    return re.sub(r"<!--", r"<\\!--", re.sub(r"</(script)", r"<\\/\1", source, flags=re.IGNORECASE))


REDIRECT_SCRIPT = r"""
if (window.top === window.self) {
  var bar = location.pathname.replace(/^(\/r\/[^\/]+)\/[0-9]+\/([0-9a-f]{64})\/*$/, "$1/$2");
  if (bar !== location.pathname) location.replace(bar);
}
"""


# Served in place of a page whose notes file is there and cannot be read: the page with no notes
# would say that there are none. It loads the page again each second.
UNREAD_WORDS = {"title": "Notes not readable",
                "text": "Your notes cannot be read at this moment. This page tries again by itself."}
UNREAD_PAGE = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta http-equiv="refresh" content="1">
<title>{UNREAD_WORDS["title"]}</title></head><body style="margin:0;background:#16181d;color:#d8dce4;font:15px system-ui,sans-serif">
<p role="status" style="padding:24px">{UNREAD_WORDS["text"]}</p>
</body></html>
"""


def build_page(page_text, layer_source, state):
    """`page_text` with the state block, the redirect script, the layer and the
    script that boots it inserted before its last closing body tag that is real
    markup (appended when there is none). The redirect sends a page opened as the
    top window to its review's bar, the page address without its document index;
    the page inside the bar's frame stays where it is."""
    tail = (f'<script type="application/json" id="compass-notes-state">{json_for_script(state)}</script>'
            f"<script>{script_safe(REDIRECT_SCRIPT)}</script>"
            f"<script>{script_safe(layer_source)}</script>"
            f"<script>{script_safe(HOST_SCRIPT)}</script>")
    closes = list(re.finditer(r"</body\s*>", mask_inert(page_text), flags=re.IGNORECASE))
    end = closes[-1].start() if closes else len(page_text)
    return page_text[:end] + tail + page_text[end:]


READ_ONLY_SCRIPT = r"""
(function () {
  var made = window.CompassCharacter;
  if (!made || typeof made.create !== "function" || !document.body) return;
  var words = "__WORDS__";
  made.create({ doc: document, root: document.body, look: "state_lifecycle_open", words: function () { return words; } });
})();
""".replace("__WORDS__", web.STATE_WORDS["to_read"])


def build_read_only_page(page_text, layer_source):
    """`page_text` for a page to read: the redirect script, `layer_source` (the
    state list and the character) and the script that draws the character,
    inserted before the last closing body tag that is real markup. It carries no
    note layer, no state block and no host script, so nothing on it posts to the
    service."""
    tail = (f"<script>{script_safe(REDIRECT_SCRIPT)}</script>"
            f"<script>{script_safe(layer_source)}</script>"
            f"<script>{script_safe(READ_ONLY_SCRIPT)}</script>")
    closes = list(re.finditer(r"</body\s*>", mask_inert(page_text), flags=re.IGNORECASE))
    end = closes[-1].start() if closes else len(page_text)
    return page_text[:end] + tail + page_text[end:]


def message_key(message):
    """What makes two messages one: the author and the time, else the whole."""
    if isinstance(message, dict) and message.get("author") and message.get("at"):
        return json.dumps([message["author"], message["at"]])
    return json.dumps(message, sort_keys=True, default=str)


def note_keys(note):
    """The keys of what a note holds that a page must be told of: one per
    message, and one for its confidence as last set or cleared."""
    messages = note.get("messages") if isinstance(note.get("messages"), list) else []
    keys = {message_key(m) for m in messages}
    if "confidence" in note:
        keys.add(json.dumps(["confidence", note.get("confidence"), note.get("confidence_at")], default=str))
    return keys


def remember_notes(known, notes):
    """Add each note's keys (`note_keys`) to `known`, `{note id: {key}}`."""
    for note in notes:
        if isinstance(note, dict) and isinstance(note.get("id"), str):
            known.setdefault(note["id"], set()).update(note_keys(note))


def holds_more(notes, knowns):
    """Whether `notes` holds a note, or a message or confidence of one, that
    none of the `knowns` maps has."""
    for note in notes:
        if not isinstance(note, dict):
            continue
        held = set()
        found = False
        for known in knowns:
            if note.get("id") in known:
                found = True
                held |= known[note["id"]]
        if not found:
            return True
        if any(key not in held for key in note_keys(note)):
            return True
    return False


def tour_plan(body):
    """The `tour_plan` of a notes body: the document position of each step of
    the review's tour, or [] when it holds none."""
    plan = body.get("tour_plan") if body else None
    return plan if isinstance(plan, list) and all(type(at) is int and at >= 0 for at in plan) else []


def tour_key(body):
    """What tells one stored tour from another: its steps and its plan."""
    tour = body.get("tour") if body else None
    return json.dumps([tour if isinstance(tour, list) else [], tour_plan(body)], sort_keys=True)


def tell_fault(error):
    """What went wrong in an OSError, for a person: the file by its name alone."""
    named = error.filename2 or error.filename
    return str(error) if named is None else f"{error.strerror}: {Path(os.fsdecode(named)).name}"


def view_of(value):
    """`value` when it is the name of a page load, else "", the name of a page
    that gives none."""
    return value if isinstance(value, str) and _PAGE.fullmatch(value) else ""


def frame_notes(id_map, file_notes):
    """The file's notes as a page whose renamed notes are `id_map` (the page's id
    to the file's id) knows them: a note under a renamed id carries the page's
    id, and a note holding an id the page uses for another note is left out."""
    if not id_map:
        return file_notes
    back = {file_id: page_id for page_id, file_id in id_map.items()}
    shown = []
    for note in file_notes:
        if not isinstance(note, dict):
            shown.append(note)
        elif note.get("id") in back:
            shown.append({**note, "id": back[note["id"]]})
        elif note.get("id") not in id_map:
            shown.append(note)
    return shown


def proposals_of(notes):
    """`{(note id, card id, time)}` for each move a note of `notes` proposes."""
    found = set()
    for note in notes:
        proposal = note.get("proposal") if isinstance(note, dict) else None
        if isinstance(proposal, dict) and isinstance(proposal.get("card_id"), str):
            found.add((note.get("id"), proposal["card_id"], proposal.get("at")))
    return found


def read_text(path):
    try:
        return reviewlib.read_released_text(path)
    except (OSError, UnicodeDecodeError):
        return None


def parse_notes_text(text):
    """The notes body in `text`, or None when it is not whole JSON holding a
    `notes` list."""
    try:
        body = json.loads(text)
    except ValueError:
        return None
    return body if isinstance(body, dict) and isinstance(body.get("notes"), list) else None


def refuse_constant(name):
    raise ValueError(f"{name} is not JSON")


_RECORD_LOCKS = {}
_RECORD_LOCKS_GUARD = threading.Lock()


def get_record_lock(path):
    """The lock that serializes saves of the file `path` across every review
    this service holds. The key is the file's device and inode, so every hard
    link name of one file shares a lock; a path that is not a file yet is keyed
    by its resolved path."""
    try:
        stat = path.stat()
        key = (stat.st_dev, stat.st_ino) if stat.st_ino else os.path.normcase(str(path.resolve()))
    except OSError:
        key = os.path.normcase(str(path.resolve()))
    with _RECORD_LOCKS_GUARD:
        return _RECORD_LOCKS.setdefault(key, threading.Lock())


def read_record_bytes(path):
    """The bytes of a record, waited for while another process holds it open."""
    return reviewlib._when_released(path.read_bytes)


def hash_saved(path, data):
    """The hex SHA-256 of what the disk holds at `path`, just written with
    `data`; that of `data` when another process keeps the file from being read."""
    try:
        held = read_record_bytes(path)
    except PermissionError:
        held = data
    return hashlib.sha256(held).hexdigest()


def write_whole(path, data, base):
    """Replace the content of the file `path` by `data`. A file with one name
    is replaced through a uniquely named sibling moved over it, so a failure
    part way leaves the old bytes. A file with several hard links is written in
    place, so every name keeps showing it: its old bytes are first copied to a
    uniquely named sibling backup and synced, the new bytes go over the old
    ones and the file is cut to their length, and the backup is removed once
    the new bytes are synced. A backup that cannot be written is an OSError
    with nothing written to `path`, and so is a `path` that cannot be opened,
    whose backup is removed; a failure while writing in place leaves
    the backup and says its name in the OSError. Either way the bytes of `path`
    are hashed again just before the change; a hash other than `base` is a
    Refusal 409 that leaves `path` as it is. While another process holds `path`
    open, each step is tried as often as a write of the notes, and a file that
    stays held is an OSError. Returns the hash of the saved file (`hash_saved`)."""
    if path.stat().st_nlink > 1:
        old = read_record_bytes(path)
        if hashlib.sha256(old).hexdigest() != base:
            raise Refusal(409, "the record changed since this page loaded it")
        backup = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.compass-backup")
        try:
            with open(backup, "xb") as copy:
                copy.write(old)
                copy.flush()
                os.fsync(copy.fileno())
        except OSError:
            with contextlib.suppress(OSError):
                backup.unlink()
            raise
        begun = False
        try:
            with reviewlib._when_released(lambda: open(path, "r+b")) as handle:
                if hashlib.sha256(handle.read()).hexdigest() != base:
                    raise Refusal(409, "the record changed since this page loaded it")
                handle.seek(0)
                begun = True
                handle.write(data)
                handle.truncate()
                handle.flush()
                os.fsync(handle.fileno())
            begun = False
        except OSError as error:
            if not begun:
                raise
            raise OSError(f"the record may be half written; its old text is kept in {backup.name} ({tell_fault(error)})") from error
        finally:
            if not begun:
                with contextlib.suppress(OSError):
                    backup.unlink()
        return hash_saved(path, data)
    staged = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.compass-save")

    def move():
        if hashlib.sha256(path.read_bytes()).hexdigest() != base:
            raise Refusal(409, "the record changed since this page loaded it")
        os.replace(staged, path)

    try:
        staged.write_bytes(data)
        reviewlib._when_released(move)
    finally:
        with contextlib.suppress(OSError):
            staged.unlink()
    return hash_saved(path, data)


class Refusal(Exception):
    """A request the service answers with `status` and writes nothing for."""

    def __init__(self, status, text):
        super().__init__(text)
        self.status = status
        self.text = text


@contextlib.contextmanager
def refuse_unreadable():
    """Read the review's files for a decision (`reviewlib.deciding`); one that
    stays unreadable is a Refusal 409 that says so."""
    try:
        with reviewlib.deciding():
            yield
    except reviewlib.FileUnreadable as error:
        raise Refusal(409, f"A file of this review cannot be read now. Try again. ({error})") from error


class Page:
    """What the service knows of one page load, named `view`, or of the pages
    that give no name: the revisions saved in its session, the copies of its
    notes last saved, and the notes file as the page was served."""

    def __init__(self, body=None, text=None, fields=None, view=""):
        self.view = view
        self.lock = threading.RLock()
        self.notes_rev = None
        self.draft_revs = {}
        self.base = {}
        self.known = {}
        self.text = text
        self.status = "null"
        self.tour = tour_key(None)
        self.proposals = set()
        self.fields = fields
        if body is not None:
            self.note_body(body)

    def note_body(self, body):
        for note in body["notes"]:
            if isinstance(note, dict) and isinstance(note.get("id"), str):
                self.base[note["id"]] = copy.deepcopy(note)
        remember_notes(self.known, body["notes"])
        if isinstance(body.get("status"), dict):
            self.status = json.dumps(body["status"], sort_keys=True)
        if isinstance(body.get("tour"), list):
            self.tour = tour_key(body)
        self.proposals = proposals_of(body["notes"])


def answer_reading(request_path):
    """`(state, count)` of the human's answer in the review's files: a state of the
    answer part of the review state list and the number of answer files; None when
    the request cannot be read."""
    request = reviewlib.read_json(request_path)
    if request is None:
        return None
    state = reviewlib.review_state(request_path, request, only=("answer",))["parts"]["answer"]
    return state, reviewlib.answer_count(request_path, request)


class Stream:
    """The state of one open event stream: what it has already sent."""

    def __init__(self, page, document=None, page_sha=None, view=""):
        self.view = view
        with page.lock:
            self.text = page.text
            self.status = page.status
            self.tour = page.tour
            self.proposals = set(page.proposals)
        self.document = document
        self.page_sha = page_sha
        self.sent = {}
        self.page_stat = None
        self.stale = False

    def page_changed(self):
        """Whether the page file `document` now differs from the page `page_sha`
        names, the hash of the page file the open page was served. The file is
        hashed again only when its size or time changes; a file that cannot be
        read keeps the last answer and is read again on the next call."""
        if self.document is None or self.page_sha is None:
            return False
        try:
            stat = self.document.stat()
            seen = (stat.st_mtime_ns, stat.st_size)
            if seen != self.page_stat:
                digest = hashlib.sha256(self.document.read_bytes()).hexdigest()
                self.page_stat = seen
                self.stale = digest != self.page_sha
        except OSError:
            pass
        return self.stale

    def next_messages(self, page, body, shown=None):
        """The host messages the notes `body` calls for (replies, tour, status, move
        proposals, in that order, so a done status finds its tour held), and note
        what is sent. `shown`, when given, is the status told in place of the
        body's."""
        notes = self.build_note_messages(page, body)
        if notes is None:
            return []
        return [*notes, *(self.build_state_messages(page, body, shown) or [])]

    def build_note_messages(self, page, body):
        """The `replies` and `tour` messages of `next_messages`, which read
        nothing but the notes; None while a save holds the page."""
        if not page.lock.acquire(timeout=PAGE_WAIT_SECONDS):
            return None
        try:
            known = {key: set(value) for key, value in page.known.items()}
        finally:
            page.lock.release()
        notes = frame_notes(reviewlib.page_ids(body, self.view), body["notes"])
        out = []
        if holds_more(notes, [known, self.sent]):
            out.append({"type": "replies", "notes": notes})
            remember_notes(self.sent, notes)
        tour = body.get("tour")
        if isinstance(tour, list) and tour and tour_key(body) != self.tour:
            self.tour = tour_key(body)
            out.append({"type": "tour", "steps": tour, "plan": tour_plan(body)})
        return out

    def build_state_messages(self, page, body, shown=None):
        """The `status` and `move-proposal` messages of `next_messages`; None
        while a save holds the page."""
        if not page.lock.acquire(timeout=PAGE_WAIT_SECONDS):
            return None
        page.lock.release()
        out = []
        status = shown or body.get("status")
        if isinstance(status, dict):
            out.extend(self.tell_status(status))
        current = proposals_of(frame_notes(reviewlib.page_ids(body, self.view), body["notes"]))
        for note_id, card_id, _ in sorted(current - self.proposals, key=str):
            out.append({"type": "move-proposal", "note": note_id, "card_id": card_id})
        self.proposals = current
        return out

    def tell_status(self, status):
        """The `status` message for `status`, a dict or None, when it differs
        from the one last told: a list of one message or none."""
        told = json.dumps(status, sort_keys=True)
        if told == (self.status or "null"):
            return []
        self.status = told
        return [{"type": "status", "status": status}]


def open_listener(port):
    """A socket listening on `port` of 127.0.0.1 that shares it with no other
    program; OSError when it is taken."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((HOST, port))
        listener.listen(socket.SOMAXCONN)
    except OSError:
        listener.close()
        raise
    return listener


class Body:
    """The body bytes of a request. Reading past them raises TimeoutError when
    the client stopped sending, and ends short when it closed."""

    def __init__(self, data, timed_out):
        self.data = data
        self.timed_out = timed_out

    def read(self, count):
        if len(self.data) < count and self.timed_out:
            raise TimeoutError
        taken, self.data = self.data[:count], self.data[count:]
        return taken


def response_head(status, headers, cache="no-store"):
    """The status line and headers of an answer. Every answer forbids sending
    its address on and reading it as another type than it names, and storing it
    unless `cache` says otherwise."""
    lines = [f"HTTP/1.0 {status} {HTTPStatus(status).phrase}", "Server: CompassReview",
             f"Date: {time.strftime('%a, %d %b %Y %H:%M:%S GMT', time.gmtime())}",
             *(f"{name}: {value}" for name, value in headers if name != "X-Content-Type-Options"),
             f"Cache-Control: {cache}", "Referrer-Policy: no-referrer", "X-Content-Type-Options: nosniff"]
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")


class Reply:
    """The answer written away from the loop, handed to its connection by
    `send`."""

    def __init__(self):
        self.data = bytearray()
        self.broken = False

    def write(self, data):
        self.data += data

    def close(self):
        self.broken = True

    def send(self, connection):
        if self.broken:
            connection.close()
        else:
            connection.write(bytes(self.data))
            connection.finish()


def claim_review(request_path):
    """Write the review's `.seen` claim, once: a claim already there is left
    as it is, so showing a review again changes no file."""
    claim = reviewlib.seen_path(request_path)
    if not claim.exists():
        claim.touch()


def note_action(args):
    """What `review --reply` or `--progress` with the words `args` does to a
    request path."""
    if args[0] == "--reply":
        return lambda path: reviewlib.reply(path, args[2], args[3])
    numbers = {flag: int(value) for flag, value in zip(args[4::2], args[5::2])}
    return lambda path: reviewlib.set_progress(path, args[2], args[3], numbers.get("--step"), numbers.get("--of"))


class Handler:
    """One request of `connection`, answered on the loop's thread unless it
    is handled apart."""

    def __init__(self, service, connection, request):
        self.service = service
        self.connection = connection
        self.command = request.method
        self.path = request.target
        self.headers = request.headers
        self.rfile = Body(request.body, request.timed_out)

    def answer(self, status, body, content_type="application/json", headers=()):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.connection.write(response_head(status, [("Content-Type", content_type),
                                                     ("Content-Length", len(data)), *headers]) + data)

    def answer_html(self, html, policy=(), status=200):
        """Answer a bar or a page, which the service's own pages alone may
        frame. `policy` holds further Content-Security-Policy directives."""
        directives = "; ".join((*policy, "frame-ancestors 'self'"))
        self.answer(status, html.encode("utf-8", "replace"), "text/html; charset=utf-8",
                    [("Content-Security-Policy", directives), ("X-Frame-Options", "SAMEORIGIN")])

    def answer_page(self, html, status=200):
        """Answer a review's page. It holds what an agent wrote and runs its
        scripts, so it gets an origin of its own however it is opened."""
        self.answer_html(html, [f"sandbox {web.PAGE_SANDBOX}"], status)

    def read_body(self, limit):
        raw = self.headers.get("Content-Length")
        if raw is None:
            raise Refusal(411, "a body needs a Content-Length")
        if not _LENGTH.fullmatch(raw.strip()):
            raise Refusal(400, "the Content-Length is not a number")
        length = int(raw)
        if length > limit:
            raise Refusal(413, "the body is too large")
        try:
            data = self.rfile.read(length)
        except TimeoutError:
            raise Refusal(408, "the body did not arrive")
        if len(data) < length:
            raise Refusal(400, "the body ended early")
        return data

    def check_host_and_origin(self, post):
        port = self.service.port
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0].lower() not in (f"{HOST}:{port}", f"localhost:{port}"):
            raise Refusal(403, "this service answers its own address only")
        if post:
            origins = self.headers.get_all("Origin") or []
            if len(origins) != 1 or origins[0].lower() not in (f"http://{HOST}:{port}", f"http://localhost:{port}"):
                raise Refusal(403, "a post must come from this service's own page")

    def handle(self):
        path = self.path.split("?", 1)[0]
        if self.command == "POST" and path.startswith("/r/"):
            return self.handle_apart()
        if self.command == "POST" and path == "/command":
            return self.handle_apart()
        held = path.endswith(("/events", "/live"))
        with contextlib.nullcontext() if held else self.service.count_request():
            self.answer_verb(self.command)

    def handle_apart(self):
        """Answer on a thread of its own: a post may wait its turn to write a
        file, and the loop goes on serving meanwhile."""
        connection, self.connection = self.connection, Reply()
        connection.hold(None)
        counted = self.service.count_request()
        counted.__enter__()

        def work():
            try:
                self.answer_verb(self.command)
            finally:
                connection.loop.call(self.connection.send, connection)
                counted.__exit__(None, None, None)

        threading.Thread(target=work, daemon=True).start()

    def answer_verb(self, verb):
        try:
            self.dispatch(verb)
        except Refusal as refusal:
            self.answer(refusal.status, {"error": refusal.text})
        except OSError:
            self.connection.close()
        except Exception as error:  # noqa: BLE001
            self.service.log(f"a request failed ({reviewloop.describe_error(error)})")
            self.answer(500, {"error": "the service could not handle this request"})

    def dispatch(self, verb):
        self.check_host_and_origin(verb == "POST")
        service = self.service
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        if verb == "OPTIONS":
            raise Refusal(405, "no such method")
        if path.startswith("/static/") and verb == "GET":
            return self.serve_asset(service, path[len("/static/"):])
        if path == "/ping" and verb == "GET":
            return self.take_ping(service)
        if path == "/stop" and verb == "POST":
            return self.stop_service()
        if path == "/command" and verb == "POST":
            return self.take_command(service)
        if path == "/arrive" and verb == "POST":
            return self.take_arrival(service)
        if path == "/state" and verb == "POST":
            return self.take_state_request(service)
        segments = path.split("/")
        if len(segments) < 3 or segments[0] != "" or segments[1] != "r":
            raise Refusal(404, "not found")
        rest = segments[2:]
        if len(rest) in (2, 3) and _TOKEN.fullmatch(rest[1]):
            return self.dispatch_bar(verb, service, rest)
        if len(rest) < 3:
            raise Refusal(403, "a page address carries its token")
        review_id = self.check_token(service, rest[0], rest[2])
        if verb == "GET" and len(rest) > 4 and rest[3] == "files":
            return self.serve_file(service, review_id, rest[1], rest[4:])
        tail = rest[3] if len(rest) == 4 else ("" if len(rest) == 3 else None)
        if (verb, tail) not in (("GET", ""), ("POST", "message"), ("GET", "events")):
            raise Refusal(404, "not found")
        request_path, request = service.open_review(review_id, read_only=tail == "" and verb == "GET")
        index = self.document_index(request, rest[1])
        if tail == "":
            return self.serve_page(service, review_id, index, request_path, request)
        if tail == "message":
            return self.take_message(service, review_id, index, request_path)
        return self.stream_events(service, review_id, index, request_path, request)

    def dispatch_bar(self, verb, service, rest):
        """The review bar and the routes behind its buttons: `rest` is the id,
        the token and, for a button, its name."""
        review_id = self.check_token(service, rest[0], rest[1])
        tail = rest[2] if len(rest) == 3 else ""
        target = parse_qs(urlsplit(self.path).query).get("go")
        if target and (verb, tail) == ("GET", ""):
            return self.take_go(service, review_id, target[0])
        if (verb, tail) not in (("GET", ""), ("GET", "record"), ("GET", "live"), ("GET", "waiting"),
                                ("POST", "verdict"), ("POST", "open"), ("POST", "done"), ("POST", "close"),
                                ("POST", "record")):
            raise Refusal(404, "not found")
        if tail == "live":
            return self.take_live(service, review_id)
        if tail == "waiting":
            return self.take_waiting(service, review_id)
        request_path, request = service.open_review(review_id, read_only=verb == "GET")
        if tail == "":
            return self.serve_bar(service, review_id, rest[1], request_path, request)
        if tail == "record":
            if verb == "GET":
                return self.load_record(service, request)
            return self.save_record(service, request_path, request)
        if tail == "verdict":
            return self.take_verdict(service, request_path, request)
        if tail == "done":
            return self.take_done(service, request_path, request)
        if tail == "close":
            return self.take_close(service, request_path, request)
        return self.open_record(service, request)

    def check_token(self, service, name, token):
        """The review id the address names, when `token` opens it. Only a name of
        the shape of an id has a token: the secret also signs messages that hold
        a NUL, which anyone can ask `/ping` for."""
        review_id = unquote(name)
        if not _ID.fullmatch(review_id) or not hmac.compare_digest(
                token.encode("utf-8"), token_for(service.secret, review_id).encode("utf-8")):
            raise Refusal(403, "the token does not open this review")
        return review_id

    def take_ping(self, service):
        nonces = parse_qs(urlsplit(self.path).query, keep_blank_values=True).get("nonce")
        body = {"service": SERVICE_NAME}
        if nonces is not None:
            if len(nonces) != 1 or not _NONCE.fullmatch(nonces[0]):
                raise Refusal(400, "a nonce is 16 to 128 letters and digits")
            body["proof"] = ping_proof(service.secret, nonces[0])
            body["challenge"] = service.challenges.issue()
        self.answer(200, body)

    def take_go(self, service, review_id, target):
        """Send the holder of one review's token on to the bar of another, so a
        list of reviews names them and holds none of their tokens. A link to a
        review it does not lead to brings the holder back to their own bar.
        Only a browser's navigation is told the address."""
        if not self.is_navigation():
            raise Refusal(403, "this address answers a browser's navigation only")
        if not _ID.fullmatch(target) or not service.leads_to(review_id, target):
            target = review_id
        self.answer(303, b"", "text/plain", [("Location", service.bar_address(target))])

    def is_navigation(self):
        """Whether a browser says this request moves a window or a frame to the
        address. A script's request cannot say so: a browser sets these headers
        itself."""
        return (self.headers.get("Sec-Fetch-Mode") == "navigate"
                and self.headers.get("Sec-Fetch-Dest") in ("document", "iframe"))

    def document_index(self, request, text):
        if not re.fullmatch(r"[0-9]{1,6}", text):
            raise Refusal(400, "the document index is a number")
        index = int(text)
        names = reviewlib.request_files(request)
        if index >= len(names) or not names[index].lower().endswith(".html"):
            raise Refusal(404, "the review has no such page")
        return index

    def check_call(self, service, name, body):
        """The challenge of the `POST /<name>` that carries `body`, once its
        headers prove that a holder of the secret sent it to this service; the
        challenge is spent. A Refusal 403 otherwise."""
        challenge = self.headers.get(reviewpost.CHALLENGE_HEADER) or ""
        given = (self.headers.get(reviewpost.PROOF_HEADER) or "").encode("utf-8", "surrogateescape")
        if not (_NONCE.fullmatch(challenge)
                and hmac.compare_digest(given, reviewpost.prove_call(
                    service.secret, name, service.port, challenge, body).encode("ascii"))
                and service.challenges.spend(challenge)):
            raise Refusal(403, "a proof of the secret is needed")
        return challenge

    def read_call(self, service, name):
        """The JSON object of the small body of a `POST /<name>` that
        `check_call` accepts."""
        try:
            data = self.read_body(STOP_BODY)
        except Refusal:
            raise Refusal(403, "a proof of the secret is needed")
        self.check_call(service, name, data)
        try:
            body = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            body = None
        if not isinstance(body, dict):
            raise Refusal(400, "the body is a JSON object")
        return body

    def serve_asset(self, service, name):
        """A shared script or style of the bar. Its name carries a digest of
        its bytes, so a browser keeps it for as long as it likes."""
        held = service.assets.get(name)
        if held is None:
            raise Refusal(404, "not found")
        etag = f'"{name.partition(".")[0]}"'
        cache = "max-age=31536000, immutable"
        if self.headers.get("If-None-Match") == etag:
            return self.connection.write(response_head(304, [("ETag", etag)], cache))
        kind = "text/javascript" if name.endswith(".js") else "text/css"
        self.connection.write(response_head(200, [("Content-Type", f"{kind}; charset=utf-8"), ("ETag", etag),
                                                  ("Content-Length", len(held))], cache) + held)

    def take_command(self, service):
        """Carry out the `review --reply` or `--progress` a command line hands
        over (`reviewpost`): the call proved with the secret, the answer too."""
        body = self.read_body(MAX_BODY)
        challenge = self.check_call(service, "command", body)
        try:
            args = json.loads(body.decode("utf-8"))["args"]
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            raise Refusal(400, "a command is a list of words")
        if not (isinstance(args, list) and all(isinstance(word, str) for word in args) and reviewpost.takes(args)):
            raise Refusal(400, "the service does not carry out this command")
        usage.record("review", service.vault)
        refused = reviewlib.notes_command(service.vault, args[1], note_action(args))
        said = ("0\n" if refused is None else f"1\ncompass review: {refused}\n").encode("utf-8", "surrogatepass")
        proof = reviewpost.prove(service.secret, "answer", challenge.encode("ascii") + bytes(1) + body + said)
        self.connection.write(response_head(200, [("Content-Type", "text/plain"), ("Content-Length", len(said)),
                                                  (reviewpost.PROOF_HEADER, proof)]) + said)

    def stop_service(self):
        service = self.service
        self.read_call(service, "stop")
        self.answer(200, {"stopping": True})
        threading.Thread(target=service.stop, daemon=True).start()

    def take_arrival(self, service):
        review_id = self.read_call(service, "arrive").get("review")
        if not isinstance(review_id, str):
            raise Refusal(400, "the review is an id")
        ArrivalRequest(service, self.connection, service.begin_arrival(review_id)).open()

    def take_state_request(self, service):
        review_id = self.read_call(service, "state").get("review")
        if not isinstance(review_id, str):
            raise Refusal(400, "the review is an id")
        self.answer(200, service.read_live_state(review_id))

    def take_waiting(self, service, review_id):
        """The next reviews of the waiting list after the first `after`."""
        after = parse_qs(urlsplit(self.path).query).get("after", [""])[0]
        if not _LENGTH.fullmatch(after):
            raise Refusal(400, "after is how many reviews the list holds")
        service.catch_up()
        found, total = service.index().read_waiting_page(review_id, int(after), web.WAITING_SHOWN)
        self.answer(200, {"items": [[rid, title] for rid, title in found if _ID.fullmatch(rid)], "count": total})

    def take_live(self, service, review_id):
        """Hold the page's request open until there is news for it."""
        if not _ID.fullmatch(review_id):
            raise Refusal(404, "no such review")
        query = parse_qs(urlsplit(self.path).query)
        page_id = (query.get("page") or [""])[0]
        if not _PAGE.fullmatch(page_id):
            raise Refusal(400, "the page is 8 to 40 letters and digits")
        seen = (query.get("seen") or [""])[0]
        mark = (query.get("at") or [""])[0]
        LiveRequest(service, self.connection, page_id, review_id,
                    int(seen) if _LENGTH.fullmatch(seen) else None, mark or None).open()

    def serve_file(self, service, review_id, index_text, relative):
        """A file beside the page at position `index_text`, streamed from disk."""
        _, request = service.open_review(review_id, read_only=True)
        index = self.document_index(request, index_text)
        # A script that sends the page to a fragment (`location.href = "#x"`) resolves it under the
        # page's <base>, this route with no file. The browser carries the fragment to the page.
        if relative == [""] and self.headers.get("Sec-Fetch-Mode") == "navigate":
            page = f"/r/{review_id}/{index}/{token_for(service.secret, review_id)}"
            return self.answer(303, b"", "text/plain", [("Location", page)])
        located = reviewlib.locate(service.vault, request)
        if located is None:
            raise Refusal(404, "the review's documents cannot be placed")
        target = reviewfiles.find(located[1][index][1].parent, reviewlib.review_dir(service.vault), relative)
        if target is None:
            raise Refusal(404, "not found")
        try:
            status, headers, source = reviewfiles.answer(target, self.headers)
        except OSError:
            raise Refusal(404, "not found")
        # The page's origin is its own, and it reads a font or fetched data only when the answer
        # names that origin. A picture, a video and a style need no such header.
        if target.suffix.lower() in CROSS_ORIGIN_READS:
            headers = [*headers, ("Access-Control-Allow-Origin", "null")]
        head = response_head(status, headers, "no-cache")
        if source is None:
            self.connection.write(head)
        else:
            self.connection.send_file(head, source)

    def serve_page(self, service, review_id, index, request_path, request):
        located = reviewlib.locate(service.vault, request)
        if located is None:
            raise Refusal(404, "the review's documents cannot be placed")
        document = located[1][index][1]
        try:
            reviewlib.load_machine(MACHINE_FILE)
        except reviewlib.MachineError as error:
            raise Refusal(500, f"the review state list cannot be used: {error}") from error
        try:
            page_bytes = Path(document).read_bytes()
            page_text = page_bytes.decode("utf-8", errors="replace")
            layer = "\n".join(path.read_text(encoding="utf-8")
                              for path in (MACHINE_FILE, LAYER_FILE, WIDGETS_FILE, CHARACTER_FILE))
        except OSError:
            raise Refusal(404, "the page or the note layer cannot be read")
        shown = reviewfiles.with_base(page_text, mask_inert(page_text))
        if reviewlib.is_read_only(request):
            reading = "\n".join(path.read_text(encoding="utf-8") for path in (MACHINE_FILE, CHARACTER_FILE))
            return self.answer_page(build_read_only_page(shown, reading))
        held = service.state_of(request_path, index)
        if held is None:
            return self.answer_page(UNREAD_PAGE, 503)
        state, text, body = held
        state["page"] = hashlib.sha256(page_bytes).hexdigest()
        state["channel"] = make_channel_key(service.secret, review_id, index)
        shown_on = body.get("tour_seen_page") if isinstance(body, dict) else None
        if isinstance(shown_on, str) and shown_on != state["page"] and state["seen_round"] >= 1:
            state["seen_round"] -= 1
        closed = reviewlib.has_ended(request_path, request)
        if closed:
            state["finished"] = True
        else:
            state["view"] = secrets.token_hex(8)
            fields = reviewlib.page_fields(page_text)
            service.add_page(review_id, index, Page(body, text, fields), Page(body, text, fields, state["view"]))
        html = build_page(shown, layer, state)
        if not closed:
            with contextlib.suppress(OSError):
                claim_review(request_path)
        self.answer_page(html)

    def serve_bar(self, service, review_id, token, request_path, request):
        index = service.index()
        service.catch_up()
        # Taken before the review is read, so a change made while the bar is drawn reads as news.
        seen, mark = index.version, service.bar_mark(review_id)
        with index.reading(review_id):
            self.draw_bar(service, review_id, token, request_path, request, {"seen": seen, "at": mark})

    def build_stalled_line(self, service, review_id, request_path):
        """What the bar's top line says when the review waits on the human
        rather than on Compass, or None."""
        shown = reviewlib.read_shown_status(request_path)
        words = reviewlib.word_status(shown)
        if words is None:
            return None
        state = "stopped" if shown["state"] == "session_gone" else shown["state"]
        other = shown.get("waiting_on")
        return {"state": state, "words": words,
                "url": service.build_go_address(review_id, other) if other and _ID.fullmatch(other) else None}

    def draw_bar(self, service, review_id, token, request_path, request, push):
        located = reviewlib.locate(service.vault, request)
        if located is None:
            raise Refusal(404, "the review's documents cannot be placed")
        read_only = reviewlib.is_read_only(request)
        current = {} if read_only else reviewlib.current_verdicts(request_path, request)
        asked = {} if read_only else reviewlib.open_questions(service.vault, request_path, request,
                                                              range(len(located[1])))
        listed = []
        for index, (rel, path) in enumerate(located[1]):
            page = f"/r/{review_id}/{index}/{token}" if rel.lower().endswith(".html") else None
            listed.append({"title": web.document_title(path, rel), "page": page, "verdict": current.get(index),
                           "rel": rel, "open_questions": asked.get(index, []),
                           "channel": (make_channel_key(service.secret, review_id, index)
                                       if page and not read_only else None)})
        closed = reviewlib.has_ended(request_path, request)
        if not closed and not read_only:
            with contextlib.suppress(OSError):
                claim_review(request_path)
        working = not closed and reviewlib.compass_works(request_path)
        answer = None if closed else reviewlib.review_state(request_path, request, only=("answer",))["parts"]["answer"]
        activity = reviewlib.working_text(request_path)
        stalled = self.build_stalled_line(service, review_id, request_path)
        following = None
        if closed:
            following = reviewlib.next_version(request_path, request)
            if following is not None and following["id"] is not None:
                following = {"url": service.build_go_address(review_id, following["id"])}
        newest, total = service.index().read_waiting_page(review_id, 0, web.WAITING_SHOWN)
        waiting = [{"title": title, "url": service.build_go_address(review_id, other)}
                   for other, title in newest if _ID.fullmatch(other)]
        bar = web.bar_html(request.get("title"), listed, finished=closed, working=working, answer=answer,
                           activity=activity, following=following, project=service.vault.resolve().parent.name,
                           waiting=waiting, push=push, waiting_count=total, read_only=read_only,
                           stalled=stalled, own_waits=reviewlib.waits_on_human(request_path, request),
                           asset=service.keep_asset)
        self.answer_html(bar)

    def read_object(self, keys, limit=BAR_BODY, exact=False):
        """The JSON object in the body, holding no key outside `keys` (and,
        with `exact`, every one of them)."""
        try:
            body = json.loads(self.read_body(limit).decode("utf-8"), parse_constant=refuse_constant)
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise Refusal(400, "the body is not JSON")
        if not isinstance(body, dict) or not set(body) <= keys or (exact and set(body) != keys):
            raise Refusal(400, f"the body is an object holding {', '.join(sorted(keys))} only")
        return body

    def position_in(self, request, body):
        """The 0-based position of the listed document the body names."""
        position = body.get("document")
        if type(position) is not int:
            raise Refusal(400, "document is the position of a listed document, a whole number")
        if not 0 <= position < len(reviewlib.request_files(request)):
            raise Refusal(404, "the review has no such document")
        return position

    def refuse_open_questions(self, service, request_path, request, positions):
        """Refuse with 409 and the words of the state list when a document among
        `positions` holds a question with no answer."""
        with refuse_unreadable():
            if reviewlib.is_closed(request_path, request):
                return
            held = reviewlib.open_questions(service.vault, request_path, request, positions)
        count = sum(len(ids) for ids in held.values())
        if count:
            raise Refusal(409, reviewlib.open_questions_words(count))

    def refuse_read_only(self, request):
        """Refuse with 409 a write to a page to read."""
        if reviewlib.is_read_only(request):
            raise Refusal(409, reviewlib.READ_ONLY_REFUSAL)

    def take_verdict(self, service, request_path, request):
        self.refuse_read_only(request)
        body = self.read_object({"document", "verdict", "note"})
        position = self.position_in(request, body)
        word = body.get("verdict")
        if not isinstance(word, str) or word not in reviewlib.VERDICTS:
            raise Refusal(400, "the verdict is approved or changes")
        note = body.get("note", "")
        note = "" if note is None else note
        if not isinstance(note, str):
            raise Refusal(400, "the note is text")
        if word == "changes" and not note.strip():
            raise Refusal(400, "a request for changes carries a note")
        if word == "approved":
            self.refuse_open_questions(service, request_path, request, reviewlib.unit_positions(request, position))
        try:
            with service.writing, refuse_unreadable():
                positions = reviewlib.answer_document(request_path, request, position, word, note)
        except reviewlib.AnswerRefused as refused:
            raise Refusal({"closed": 410, "settled": 409, "read_only": 409}.get(refused.reason, 400), str(refused))
        except reviewlib.LockTimeout as error:
            raise Refusal(503, str(error))
        except reviewlib.NotesError as error:
            raise Refusal(400, str(error))
        except OSError as error:
            raise Refusal(503, f"the review files could not be written ({tell_fault(error)})")
        self.answer(200, {"type": "answered", "verdict": word, "documents": positions})

    def take_close(self, service, request_path, request):
        """Close a page to read by writing its `<id>.closed`."""
        self.read_object(set())
        if not reviewlib.is_read_only(request):
            raise Refusal(409, "only a page to read closes this way")
        try:
            reviewlib.close(service.vault, request["id"])
        except OSError as error:
            raise Refusal(503, f"the review files could not be written ({tell_fault(error)})")
        self.answer(200, {"type": "closed"})

    def take_done(self, service, request_path, request):
        self.refuse_read_only(request)
        self.read_object(set())
        with refuse_unreadable():
            current = reviewlib.current_verdicts(request_path, request)
            moved = reviewlib.taken_over_positions(request_path, request)
        self.refuse_open_questions(service, request_path, request,
                                   [i for i in range(len(reviewlib.request_files(request)))
                                    if i not in moved and current.get(i) != "approved"])
        try:
            with service.writing, refuse_unreadable():
                positions = reviewlib.finish(request_path)
        except reviewlib.AnswerRefused as refused:
            raise Refusal({"closed": 410, "working": 409, "read_only": 409}.get(refused.reason, 400), str(refused))
        except reviewlib.LockTimeout as error:
            raise Refusal(503, str(error))
        except reviewlib.NotesError as error:
            raise Refusal(400, str(error))
        except OSError as error:
            raise Refusal(503, f"the review files could not be written ({tell_fault(error)})")
        self.answer(200, {"type": "finished", "documents": positions})

    def find_record(self, service, request, position):
        """The Markdown record file of the listed document at `position`: the
        `.md` beside a page, the document itself when it is Markdown."""
        located = reviewlib.locate(service.vault, request)
        if located is None:
            raise Refusal(404, "the review's documents cannot be placed")
        record = located[1][position][1]
        if record.suffix.lower() == ".html":
            record = record.with_suffix(".md")
        if record.suffix.lower() != ".md":
            raise Refusal(404, "only a Markdown record opens in an editor")
        try:
            record = record.resolve()
            record.relative_to(located[2].resolve())
        except ValueError:
            raise Refusal(404, "the record is outside the project")
        if not record.is_file():
            raise Refusal(404, "no record beside this document")
        return record

    def open_record(self, service, request):
        body = self.read_object({"document"})
        position = self.position_in(request, body)
        record = self.find_record(service, request, position)
        kind, target = editor_launch(service.vault, record)
        try:
            launch_editor(kind, target)
        except LaunchBlocked:
            return self.answer(503, {"type": "blocked", "error": LAUNCHES_OFF})
        except OSError as error:
            raise Refusal(502, f"the editor could not be started ({tell_fault(error)})")
        self.answer(200, {"type": "opened", "editor": name_editor(kind, target)})

    def load_record(self, service, request):
        """Answer the record at `?document=<i>` with its text and the hash of
        its bytes."""
        query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        values = query.get("document", [])
        if set(query) != {"document"} or len(values) != 1 or not re.fullmatch(r"[0-9]{1,6}", values[0]):
            raise Refusal(400, "document is the position of a listed document, a whole number")
        position = int(values[0])
        if position >= len(reviewlib.request_files(request)):
            raise Refusal(404, "the review has no such document")
        record = self.find_record(service, request, position)
        try:
            data = record.read_bytes()
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise Refusal(422, "the record is not UTF-8 text")
        except OSError as error:
            raise Refusal(503, f"the record could not be read ({tell_fault(error)})")
        self.answer(200, {"type": "record", "document": position, "text": text,
                          "hash": hashlib.sha256(data).hexdigest()})

    def save_record(self, service, request_path, request):
        """Replace the record at the body's `document` with its `text` when its
        bytes still have the hash `base`, then answer the hash of what the disk
        holds."""
        self.refuse_read_only(request)
        body = self.read_object({"document", "text", "base"}, limit=MAX_BODY, exact=True)
        position = self.position_in(request, body)
        text, base = body["text"], body["base"]
        if not isinstance(text, str) or not isinstance(base, str):
            raise Refusal(400, "text and base are strings")
        if not text.strip():
            raise Refusal(400, "an empty text would empty the record")
        if not base.isascii():
            raise Refusal(400, "base is the hash the record was loaded with")
        try:
            data = text.encode("utf-8")
        except UnicodeEncodeError:
            raise Refusal(400, "the text is not valid Unicode")
        record = self.find_record(service, request, position)
        try:
            with reviewlib.while_open(request_path), get_record_lock(record), refuse_unreadable():
                if reviewlib.compass_works(request_path):
                    raise Refusal(409, "Compass is working on your send")
                try:
                    held = hashlib.sha256(read_record_bytes(record)).hexdigest()
                except OSError as error:
                    raise Refusal(503, f"the record could not be read ({tell_fault(error)})")
                if not hmac.compare_digest(held.encode("ascii"), base.encode("ascii")):
                    raise Refusal(409, "the record changed since this page loaded it")
                written = write_whole(record, data, held)
        except reviewlib.AnswerRefused as refused:
            raise Refusal(409 if refused.reason == "read_only" else 410, str(refused))
        except reviewlib.LockTimeout as error:
            raise Refusal(503, str(error))
        except OSError as error:
            raise Refusal(503, f"the record could not be written ({tell_fault(error)})")
        self.answer(200, {"type": "saved", "document": position, "hash": written})

    def take_message(self, service, review_id, index, request_path):
        self.refuse_read_only(reviewlib.read_json(request_path))
        raw = self.read_body(MAX_BODY)
        try:
            message = json.loads(raw.decode("utf-8"), parse_constant=refuse_constant)
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise Refusal(400, "the body is not JSON")
        view = view_of(message.get("view")) if isinstance(message, dict) else ""
        page = service.page(review_id, index, view)
        if isinstance(message, dict) and message.get("type") in ("answer", "widget") and page.fields is None:
            page.fields = self.read_fields(service, request_path, index)
        try:
            with reviewlib.while_open(request_path):
                rev = self.save_message(page, message, request_path, index, view)
        except reviewlib.AnswerRefused as refused:
            raise Refusal(409 if refused.reason == "read_only" else 410, str(refused))
        except reviewlib.LockTimeout as error:
            raise Refusal(503, str(error))
        except reviewlib.NotesError as error:
            raise Refusal(409, str(error))
        except (TypeError, AttributeError, KeyError, ValueError):
            raise Refusal(400, "the message holds a value of the wrong shape")
        except OSError as error:
            raise Refusal(503, f"the review files could not be written ({tell_fault(error)})")
        self.answer(200, {"type": "saved", "rev": rev})

    def read_fields(self, service, request_path, index):
        """`{answer id: {"about", "choices"}}` of the page at `index`, `{}` when
        the page cannot be read."""
        request = reviewlib.read_json(request_path)
        located = reviewlib.locate(service.vault, request) if request is not None else None
        if located is None:
            return {}
        try:
            text = Path(located[1][index][1]).read_bytes().decode("utf-8", errors="replace")
        except (OSError, IndexError):
            return {}
        return reviewlib.page_fields(text)

    def save_message(self, page, message, request_path, index, view=""):
        """Check one message of the layer and write it; the rev it carries."""
        kind = message.get("type") if isinstance(message, dict) else None
        sent, loaded = (), None
        if view:
            if isinstance(message.get("of"), list):
                sent = [n for n in message["of"] if isinstance(n, dict) and isinstance(n.get("id"), str)]
            if isinstance(message.get("loaded"), list):
                loaded = {i for i in message["loaded"] if isinstance(i, str)}
        rev = message.get("rev") if isinstance(message, dict) else None
        if kind in ("notes", "draft", "answer", "widget") and rev is not None and (type(rev) is not int or rev < 0):
            raise Refusal(400, "a rev is a whole number")
        if kind == "answer":
            answer_id, choice, text = message.get("id"), message.get("choice"), message.get("text")
            if not isinstance(answer_id, str) or not answer_id.strip():
                raise Refusal(400, "an answer names its id")
            if not isinstance(text, str):
                raise Refusal(400, "an answer's text is a string")
            if choice is not None and not isinstance(choice, str):
                raise Refusal(400, "an answer's choice is one word or null")
            field = (page.fields or {}).get(answer_id)
            if field is None:
                raise Refusal(400, "the page holds no answer with that id")
            if choice and not any(choice in held["choices"] for held in page.fields.values()):
                raise Refusal(400, "the page does not offer that choice")
            with page.lock:
                reviewlib.save_answer(request_path, index, answer_id, choice, text, field["about"])
            return rev
        if kind == "widget":
            record = message.get("record")
            if (not isinstance(record, dict) or not isinstance(record.get("type"), str) or not record["type"].strip()
                    or not isinstance(record.get("id"), str) or not record["id"].strip()):
                raise Refusal(400, "a widget message holds a record with a type and an id")
            word = record.get("choice", record.get("picked"))
            if ("choice" in record or "picked" in record) and "text" in record and record["id"] in (page.fields or {}):
                self.save_message(page, {"type": "answer", "id": record["id"], "choice": None if word == "-" else word,
                                         "text": record["text"]}, request_path, index)
            with page.lock:
                try:
                    reviewlib.save_widget(request_path, index, record)
                except reviewlib.NotesError as error:
                    raise Refusal(400, str(error))
            return rev
        if kind == "notes":
            if not isinstance(message.get("notes"), list):
                raise Refusal(400, "notes is a list")
            with page.lock:
                if page.notes_rev is not None and rev is not None and rev < page.notes_rev:
                    raise Refusal(409, "a newer save of the notes is already written")
                changed = message.get("changed") if view and isinstance(message.get("changed"), dict) else {}
                changed = {k: v for k, v in changed.items() if isinstance(v, list)}
                reviewlib.save_page_notes(request_path, index, message["notes"], page.base, {}, view, loaded, changed)
                sent = [n for n in message["notes"] if isinstance(n, dict) and isinstance(n.get("id"), str) and n["id"]]
                for note in sent:
                    page.base[note["id"]] = copy.deepcopy(note)
                remember_notes(page.known, sent)
                if rev is not None:
                    page.notes_rev = rev if page.notes_rev is None else max(page.notes_rev, rev)
            return rev
        if kind == "draft":
            if not isinstance(message.get("note"), str) or not isinstance(message.get("text"), str):
                raise Refusal(400, "a draft is a note id and a text")
            with page.lock:
                if rev is not None and rev < page.draft_revs.get(message["note"], 0):
                    raise Refusal(409, "a newer draft is already written")
                clears = message.get("clears") if view and isinstance(message.get("clears"), list) else None
                reviewlib.save_draft(request_path, index, message["note"], message["text"], view, sent, loaded, clears)
                if rev is not None:
                    page.draft_revs[message["note"]] = rev
            return rev
        if kind == "send":
            names = message.get("notes")
            if not isinstance(names, list) or not all(isinstance(i, str) for i in names):
                raise Refusal(400, "a send names a list of note ids")
            if message.get("at") is not None and not isinstance(message.get("at"), str):
                raise Refusal(400, "a send's time is text")
            with page.lock:
                reviewlib.write_send(request_path, index, names, message.get("at"), view, sent, loaded)
            return None
        if kind == "tour":
            if message.get("seen") is not True or type(message.get("round")) is not int or message["round"] < 1:
                raise Refusal(400, "a tour mark is seen and a round from 1")
            with page.lock:
                shown_on = message.get("page")
                reviewlib.mark_tour_seen(request_path, index, message["round"],
                                         shown_on if isinstance(shown_on, str) and _TOKEN.fullmatch(shown_on) else None)
            return None
        if kind == "move-accepted":
            note, card = message.get("note"), message.get("card_id")
            if not isinstance(note, str) or not note or not isinstance(card, str) or not card:
                raise Refusal(400, "a move names a note and a card")
            with page.lock:
                reviewlib.accept_move(request_path, index, note, card, view, sent, loaded)
            return None
        raise Refusal(400, "an unknown message")

    def stream_events(self, service, review_id, index, request_path, request):
        query = parse_qs(urlsplit(self.path).query)
        view = view_of(query.get("view", [""])[0])
        page = service.page(review_id, index, view)
        served = query.get("page", [""])[0]
        located = reviewlib.locate(service.vault, request)
        document = Path(located[1][index][1]) if located is not None and _TOKEN.fullmatch(served) else None
        stream = Stream(page, document, served if document is not None else None, view)
        EventRequest(service, self.connection, review_id, index, request_path, page, stream).open()


def build_json_answer(body):
    """The bytes of a whole answer holding `body` as JSON."""
    data = json.dumps(body).encode("utf-8")
    return response_head(200, [("Content-Type", "application/json"), ("Content-Length", len(data))]) + data


class Held:
    """A request kept open. The service's hub calls `check` when the files of
    its review change."""

    def __init__(self, service, connection, review_id):
        self.service = service
        self.connection = connection
        self.review_id = review_id
        self.hub = service.httpd.hub
        self.done = False

    def keep(self, on_stop=None, on_gone=None):
        """Hold the request. `on_gone` (default `close`) runs when its client
        closes the connection first."""
        self.hub.add(self)
        self.connection.hold(on_gone or self.close, on_stop)

    def close(self):
        """Forget the request: its client went or its answer is sent."""
        if not self.done:
            self.done = True
            self.hub.remove(self)

    def finish(self):
        self.close()
        self.connection.finish()


class EventRequest(Held):
    """The event stream of one open page."""

    def __init__(self, service, connection, review_id, index, request_path, page, stream):
        super().__init__(service, connection, review_id)
        self.index = index
        self.request_path = request_path
        self.page = page
        self.stream = stream
        self.answer_sent = None
        self.watched = None
        self.again_timer = None
        # The pause before the next read of what was held, 0 when nothing was.
        self.held_pause = 0

    def open(self):
        self.connection.write(response_head(200, [("Content-Type", "text/event-stream")]))
        self.service.count_connection(1)
        if self.stream.document is not None and self.hub.watch is not None:
            folder = self.stream.document.parent
            self.hub.watch.add(folder)
            self.watched = (dirwatch.folder_key(folder), os.path.normcase(self.stream.document.name))
        self.keep()
        self.check()

    def close(self):
        if not self.done:
            super().close()
            if self.again_timer is not None:
                self.again_timer.cancel()
            self.service.count_connection(-1)

    def send(self, message):
        self.connection.write(b"data: " + json.dumps(message).encode("utf-8") + b"\n\n")

    def check(self):
        try:
            with self.service.index().reading(self.review_id):
                self._send_news()
        except Exception as error:  # noqa: BLE001
            self.service.log(f"a page's event stream failed ({reviewloop.describe_error(error)})")
            self.finish()

    def _send_news(self):
        path = self.request_path
        if not self.service.review_is_open(path):
            if Path(path).exists() and reviewlib.has_ended(path):
                self.send({"type": "finished"})
            return self.finish()
        stream = self.stream
        if stream.page_changed() and not reviewlib.compass_works(path):
            self._tell_answer()
            self.send({"type": "page-changed"})
            return self.finish()
        # The loop serves every page, so a file held by another process is read on a later
        # check in place of being waited for here.
        text, held = None, False
        try:
            text = Path(reviewlib.notes_path(path, self.index)).read_text(encoding="utf-8")
        except PermissionError:
            held = True
        except (OSError, UnicodeDecodeError):
            pass
        body = parse_notes_text(text) if text is not None and text != stream.text else None
        former = stream.text
        # A reply leaves before the review's state is judged from its other files.
        if body is not None:
            messages = stream.build_note_messages(self.page, body)
            if messages is None:
                body, held = None, True
            else:
                stream.text = text
                for message in messages:
                    self.send(message)
        self._tell_answer()
        shown, again = reviewlib.judge_status(path)
        judged = shown if shown and shown.get("judged") else None
        if body is not None:
            messages = stream.build_state_messages(self.page, body, judged)
            if messages is None:
                stream.text, held = former, True
            else:
                for message in messages:
                    self.send(message)
        own = parse_notes_text(stream.text) if stream.text is not None else None
        stored = own.get("status") if own and isinstance(own.get("status"), dict) else None
        for message in stream.tell_status(judged or stored):
            self.send(message)
        self.held_pause = (min(self.held_pause * 2 or HELD_READ_SECONDS, HELD_READ_LIMIT_SECONDS)
                           if held else 0)
        self._look_again_in(again)

    def _tell_answer(self):
        """Send the `answer-state` of the review when it differs from the one
        last told."""
        answer_now = answer_reading(self.request_path)
        if answer_now is not None and answer_now != self.answer_sent:
            self.answer_sent = answer_now
            self.send({"type": "answer-state", "state": answer_now[0], "answers": answer_now[1]})

    def _look_again_in(self, again):
        """Check the stream again once a held read is due, else after `again`
        seconds, the time after which time alone may change what it tells; None
        for never."""
        if self.again_timer is not None:
            self.again_timer.cancel()
        wait = self.held_pause or (None if again is None else max(1, again))
        self.again_timer = None if wait is None else self.connection.loop.after(wait, self.check)


class LiveRequest(Held):
    """The request a review bar keeps open for news."""

    def __init__(self, service, connection, page_id, review_id, seen, mark):
        super().__init__(service, connection, review_id)
        self.page_id = page_id
        self.seen = seen
        self.mark = mark
        self.timer = None
        self.again_timer = None

    def open(self):
        self.service.count_connection(1)
        self.service.hold_page(self.page_id, self.review_id, 1)
        self.keep(on_stop=lambda: self.send({"move": None}), on_gone=self.leave)
        if HOLD_SECONDS is not None:
            self.timer = self.connection.loop.after(HOLD_SECONDS, lambda: self.send({"move": None}))
        self.check()
        self.look_again()

    def look_again(self):
        """Check once more after the time that alone may change the bar."""
        self.again_timer = None
        if self.done or self.mark is None:
            return
        again = self.service.judge_again(self.review_id)
        if again is not None:
            self.again_timer = self.connection.loop.after(max(1, again), self.look_later)

    def look_later(self):
        self.check()
        self.look_again()

    def close(self):
        if not self.done:
            super().close()
            for timer in (self.timer, self.again_timer):
                if timer is not None:
                    timer.cancel()
            self.service.hold_page(self.page_id, self.review_id, -1)
            self.service.count_connection(-1)

    def send(self, body):
        if not self.done:
            self.connection.write(build_json_answer(body))
            self.finish()

    def leave(self):
        """The client closed the request before its answer: the page was
        navigated away or its tab closed."""
        if not self.done:
            self.close()
            self.service.drop_page(self.page_id)

    def check(self):
        """Answer with what is new for this page, its own review included."""
        self.check_others()
        if not self.done and self.mark is not None:
            mark = self.service.bar_mark(self.review_id)
            if mark != self.mark:
                self.send({"move": None, "changed": mark})

    def check_others(self):
        """Answer with a move or a change of the waiting list."""
        if self.done:
            return
        move = self.service.beat(self.page_id, self.review_id)
        if move is not None:
            return self.send({"move": self.service.build_go_address(self.review_id, move.rsplit("/", 2)[1])})
        if self.seen is not None:
            news = self.service.waiting_news(self.review_id, self.seen)
            if news is not None:
                self.send({"move": None, "waiting": news})


class ArrivalRequest(Held):
    """`/arrive`: answered once the pages a new review was offered to have
    shown up, or after `MOVE_WAIT_SECONDS`."""

    def __init__(self, service, connection, arrival):
        super().__init__(service, connection, arrival["review"])
        self.arrival = arrival
        self.timer = None

    def open(self):
        self.counted = self.service.count_request()
        self.counted.__enter__()
        self.keep(on_stop=self.answer)
        self.timer = self.connection.loop.after(MOVE_WAIT_SECONDS, self.answer)
        self.check()

    def close(self):
        if not self.done:
            super().close()
            if self.timer is not None:
                self.timer.cancel()
            self.service.end_arrival(self.arrival)
            self.counted.__exit__(None, None, None)

    def check(self):
        if not self.done and self.service.step_arrival(self.arrival):
            self.answer()

    def answer(self):
        if self.done:
            return
        moved, here = self.service.count_arrival(self.arrival)
        data = json.dumps({"moved": moved, "here": here}).encode("utf-8")
        self.connection.write(response_head(200, [("Content-Type", "application/json"),
                                                  ("Content-Length", len(data))]) + data)
        self.finish()


class Hub:
    """What a running service holds open: the requests by the review and page
    file they wait on, the folder watch and the two timers."""

    def __init__(self, loop):
        self.loop = loop
        self.watch = None
        self.home = None
        self.told_version = None
        self.reviews = {}
        self.pages = {}
        self.live = set()
        self.arrivals = set()
        self.idle_timer = None
        self.trim_timer = None
        self.age_timer = None
        self.age_due = None

    def add(self, held):
        self.reviews.setdefault(held.review_id, set()).add(held)
        if isinstance(held, LiveRequest):
            self.live.add(held)
        elif isinstance(held, ArrivalRequest):
            self.arrivals.add(held)
        elif held.watched is not None:
            self.pages.setdefault(held.watched, set()).add(held)

    def remove(self, held):
        for table, key in ((self.reviews, held.review_id), (self.pages, getattr(held, "watched", None))):
            holders = table.get(key)
            if holders is not None:
                holders.discard(held)
                if not holders:
                    del table[key]
        watched = getattr(held, "watched", None)
        if (watched is not None and self.watch is not None and watched[0] != self.home
                and not any(folder == watched[0] for folder, _ in self.pages)):
            self.watch.remove(watched[0])
        self.live.discard(held)
        self.arrivals.discard(held)


class Challenges:
    """The one-time values a service hands out in its `/ping` answers, each
    for one call. A challenge holds its deadline and a signature under a key of
    this service alone, so handing one out keeps nothing, and a caller who only
    pings can neither fill the service nor push out another caller's challenge.
    `spent` is `{challenge: deadline}` of those used and still in time."""

    def __init__(self):
        self.key = secrets.token_bytes(32)
        self.lock = threading.Lock()
        self.spent = {}

    def sign(self, head):
        return hmac.new(self.key, head.encode("ascii"), hashlib.sha256).hexdigest()[:32]

    def issue(self):
        head = f"{secrets.token_hex(16)}{round((time.monotonic() + CHALLENGE_SECONDS) * 1000):016x}"
        return head + self.sign(head)

    def spend(self, challenge):
        """Whether this service handed out `challenge`, a word of ascii letters
        and digits, it is in time and is not spent; it is spent now."""
        head, signature = challenge[:-32], challenge[-32:]
        if len(head) != 48 or not hmac.compare_digest(signature.encode("ascii"), self.sign(head).encode("ascii")):
            return False
        deadline, now = int(head[32:], 16) / 1000, time.monotonic()
        with self.lock:
            self.spent = {used: until for used, until in self.spent.items() if until >= now}
            if deadline < now or challenge in self.spent:
                return False
            self.spent[challenge] = deadline
        return True


class Service:
    """One project's note service. `port` is the first port tried."""

    def __init__(self, compass_vault, port=None, idle_seconds=IDLE_SECONDS):
        self.vault = Path(compass_vault)
        self.port = default_port() if port is None else port
        self.idle_seconds = idle_seconds
        held = read_own_info(self.vault)
        self.secret = held["secret"] if held else secrets.token_urlsafe(32)
        self.challenges = Challenges()
        self.halted = threading.Event()
        # `{name: bytes}` of the scripts and styles the bars it drew load.
        self.assets = {}
        # Held while an answer's files are written, so they are told as one change.
        self.writing = threading.Lock()
        # For each document, the pages that give no name, and the page loads by their name.
        self.pages = {}
        self.views = {}
        self.connections = 0
        self.httpd = None
        self.thread = None
        self.lock = threading.RLock()
        self.log_lock = threading.Lock()
        self.viewers = {}
        self.taken = set()
        self.superseded = set()
        self.landings = collections.deque(maxlen=256)
        self.tickets = itertools.count(1)
        self.entered = False
        self.stopped = False
        self.begun = False
        self.requests = 0
        self.code_watch = None
        self.respawned = False
        self.moved = threading.Condition()
        self.moves = 0
        self.index_held = None
        self.pruned_at = 0.0
        self.code_folders = None
        self.trims = False
        self.idle_posted = False
        # Given the open reviews once, apart from the loop, when every review has been read.
        self.on_ready = None

    @property
    def address(self):
        return service_address({"port": self.port})

    def open_review(self, review_id, read_only=False):
        """`(request path, request)` of the review `review_id`; a Refusal when
        it is unknown or withdrawn, when its request file is there and cannot be
        read, and, unless `read_only`, when it is closed. Unless `read_only`, a
        file another process holds is waited for."""
        self.prune_pages()
        if not _ID.fullmatch(review_id):
            raise Refusal(404, "no such review")
        path = reviewlib.review_dir(self.vault) / f"{review_id}.request.json"
        with contextlib.nullcontext() if read_only else refuse_unreadable():
            request = reviewlib.read_json(path)
            if request is None and path.exists():
                raise Refusal(409, f"A file of this review cannot be read now. Try again. ({path.name})")
            if request is None or request.get("id") != review_id:
                raise Refusal(404, "no such review")
            if not read_only and reviewlib.has_ended(path, request):
                raise Refusal(410, "the review is closed")
        return path, request

    def review_is_open(self, request_path):
        return not reviewlib.has_ended(request_path)

    def read_live_state(self, review_id):
        """The live parts of review `review_id` that this service holds: how many
        bars polled for it within `LIVE_SECONDS` (`tabs`) and how many page sessions
        it keeps for it (`pages`). `connection` reads `connected` while either is
        there and `tab` reads `owner` for exactly one bar; the agent and the page's
        own state are not held here and read `unknown`. A Refusal when the review is
        unknown."""
        self.open_review(review_id, read_only=True)
        now = time.monotonic()
        with self.lock:
            tabs = sum(1 for viewer in self.viewers.values()
                       if viewer.get("review") == review_id and viewer["moving"] is None
                       and self.is_live(viewer, now))
            pages = sum(1 for held, _ in {**self.pages, **self.views} if held == review_id)
        live = {"agent": "unknown", "connection": "connected" if tabs or pages else "unknown",
                "page": "unknown", "tab": "owner" if tabs == 1 else "unknown"}
        return {"review": review_id, "live": live, "tabs": tabs, "pages": pages}

    def state_of(self, request_path, index):
        """`(state block, notes file text, notes body)` of the page at `index`:
        what the layer boots from. None when the notes file is there and cannot
        be read."""
        path = reviewlib.notes_path(request_path, index)
        text, body = None, None
        for _ in range(SHOWN_TRIES):
            with contextlib.suppress(OSError, UnicodeDecodeError):
                text = path.read_text(encoding="utf-8")
                body = parse_notes_text(text)
            if body is not None or not path.exists():
                break
            time.sleep(0.02)
        else:
            return None
        saved = {"notes": [], "draft": "", "draft_note": None, "drafts": {}, "status": None, "tour": [],
                 "tour_plan": [], "answers": {}, "widgets": []}
        seen_round = 0
        if body is not None:
            saved = {"notes": body["notes"],
                     "draft": body["draft"] if isinstance(body.get("draft"), str) else "",
                     "draft_note": body["draft_note"] if isinstance(body.get("draft_note"), str) else None,
                     "drafts": {k: v for k, v in body["drafts"].items() if isinstance(k, str) and isinstance(v, str)}
                     if isinstance(body.get("drafts"), dict) else {},
                     "status": body["status"] if isinstance(body.get("status"), dict) else None,
                     "tour": body["tour"] if isinstance(body.get("tour"), list) else [],
                     "tour_plan": tour_plan(body),
                     "answers": body["answers"] if isinstance(body.get("answers"), dict) else {},
                     "widgets": reviewlib.held_widgets(body)}
            seen_round = body["tour_seen"] if type(body.get("tour_seen")) is int else 0
        sends = max((n for n, _, _ in reviewlib.send_files(request_path)), default=0)
        request = reviewlib.read_json(request_path)
        answer = (reviewlib.review_state(request_path, request, only=("answer",))["parts"]["answer"]
                  if request is not None else "idle")
        answers = reviewlib.answer_count(request_path, request) if request is not None else 0
        shown = reviewlib.read_shown_status(request_path, request)
        if shown and shown.get("judged"):
            saved["status"] = shown
        return {"saved": saved, "sends": sends, "seen_round": seen_round, "document": index,
                "answer": answer, "answers": answers}, text, body

    def index(self):
        """The index of the project's reviews, watched from before its first
        listing."""
        with self.lock:
            if self.index_held is None or self.index_held.vault != self.vault:
                hub = self.httpd.hub if self.httpd is not None else None
                if hub is not None and hub.watch is not None:
                    hub.watch.add(reviewlib.review_dir(self.vault))
                self.index_held = reviewindex.ReviewIndex(self.vault)
            return self.index_held

    def catch_up(self):
        """Take in files the folder gained or lost that no notice has told of
        yet, and have the requests that wait on them told."""
        hub = self.httpd.hub if self.httpd is not None else None
        if hub is not None and hub.watch is not None:
            self.watch_reviews(hub)
        if self.index().sync() and hub is not None:
            self.httpd.call(self.tell_news)

    def watch_reviews(self, hub):
        """Watch the review folder. The folder of a page file is watched while
        a page of it is open, so writes elsewhere in the vault wake nothing."""
        hub.watch.add(reviewlib.review_dir(self.vault))

    def forget_pages(self, is_over):
        """Drop the page sessions of each review `is_over` names. The caller
        holds the lock."""
        for held in (self.pages, self.views):
            for key in [key for key in held if is_over(key[0])]:
                del held[key]

    def prune_pages(self):
        """Drop the page sessions of reviews that are withdrawn, closed or gone."""
        self.catch_up()
        index = self.index()
        if not index.ready:
            return
        with self.lock:
            self.forget_pages(lambda review_id: review_id not in index.open)

    def keep_asset(self, extension, text):
        """Keep `text` to be served as a `.<extension>` file; its address."""
        data = text.encode("utf-8")
        name = f"{hashlib.sha256(data).hexdigest()[:16]}.{extension}"
        self.assets.setdefault(name, data)
        return f"/static/{name}"

    def bar_address(self, review_id):
        return f"/r/{review_id}/{token_for(self.secret, review_id)}"

    def build_go_address(self, review_id, target):
        """The address by which the bar of `review_id` leads to the bar of
        `target`, holding the token of `review_id` alone."""
        return f"{self.bar_address(review_id)}?go={target}"

    def leads_to(self, review_id, target):
        """Whether the bar of `review_id` may send its holder to the bar of
        `target`: an open review, or the next version of `review_id`."""
        directory = reviewlib.review_dir(self.vault)
        path = directory / f"{target}.request.json"
        request = reviewlib.read_json(path)
        if request is None:
            return False
        if not reviewlib.has_ended(path, request):
            return True
        own_path = directory / f"{review_id}.request.json"
        own = reviewlib.read_json(own_path)
        following = None if own is None else reviewlib.next_version(own_path, own)
        return following is not None and following["id"] == target

    def bar_mark(self, review_id):
        """A short digest of what the bar of `review_id` shows of its review."""
        path = reviewlib.review_dir(self.vault) / f"{review_id}.request.json"
        with self.index().reading(review_id):
            request = reviewlib.read_json(path)
            if request is None:
                return "gone"
            ended = reviewlib.has_ended(path, request)
            seen = [ended, reviewlib.current_verdicts(path, request), reviewlib.read_shown_status(path, request)]
            if ended:
                seen.append(reviewlib.next_version(path, request))
            else:
                located = reviewlib.locate(self.vault, request)
                seen += [reviewlib.compass_works(path),
                         reviewlib.review_state(path, request, only=("answer",))["parts"]["answer"],
                         None if located is None else
                         reviewlib.open_questions(self.vault, path, request, range(len(located[1])))]
        return hashlib.sha256(json.dumps(seen, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]

    def judge_again(self, review_id):
        """The seconds after which time alone may change what the bar of
        `review_id` shows, or None."""
        path = reviewlib.review_dir(self.vault) / f"{review_id}.request.json"
        with self.index().reading(review_id):
            return reviewlib.judge_status(path)[1]

    def waiting_news(self, review_id, seen):
        """What a bar of `review_id` drawn with version `seen` of the waiting
        list has to change, or None."""
        change = self.find_waiting_change(seen, review_id)
        if change is None:
            return None
        added, removed, reset, _ = change
        index = self.index()
        return {"seen": index.version, "reset": reset, "count": len(index.waiting) - (review_id in index.waiting),
                "add": added, "remove": removed}

    def find_waiting_change(self, seen, except_id=None):
        """`(added [[id, title]], removed [id], reset, ids named)` of the waiting
        list since version `seen`, or None when it stands.
        With `reset`, `added` is the start of the whole list: so is a change of
        more reviews than a bar shows. A review that leaves, or joins below the
        newest, sends that start in `added` too, so a bar holds the newest in
        their order."""
        index = self.index()
        if index.version == seen:
            return None
        since = index.waiting_since(seen)
        reset = since is None or len(since[0]) > web.WAITING_SHOWN
        if reset:
            added, removed = index.read_waiting_page(except_id, 0, web.WAITING_SHOWN)[0], []
        else:
            added, removed = since
        if not reset:
            newest = index.read_waiting_page(except_id, 0, web.WAITING_SHOWN)[0]
            joined = [pair for pair in added if pair[0] != except_id]
            if removed or joined != newest[:len(joined)]:
                added = newest + [pair for pair in joined if pair not in newest]
        named = {rid for rid, _ in added} | set(removed)
        added = [[rid, title] for rid, title in added if rid != except_id and _ID.fullmatch(rid)]
        removed = [rid for rid in removed if rid != except_id]
        if not (added or removed or reset):
            return None
        return added, removed, reset, named

    def add_page(self, review_id, index, unnamed, named):
        """Hold what is known of a document as it was just served: `named` for
        the page load it was served to, beside those served before it, and
        `unnamed` for the pages that give no name."""
        with self.lock:
            self.pages[(review_id, index)] = unnamed
            self.keep_view(review_id, index, named)

    def page(self, review_id, index, view=""):
        """The page load `view` of a document, a new one when it is not held.
        The pages that give no name share one."""
        with self.lock:
            if not view:
                return self.pages.setdefault((review_id, index), Page())
            page = self.views.get((review_id, index), {}).get(view)
            if page is None:
                page = Page(view=view)
                self.keep_view(review_id, index, page)
            return page

    def keep_view(self, review_id, index, page):
        """Hold `page` by its name, the newest `VIEWS_HELD` of its document."""
        views = self.views.setdefault((review_id, index), {})
        views[page.view] = page
        while len(views) > VIEWS_HELD:
            del views[next(iter(views))]

    def beat(self, page_id, review_id):
        """Note that the page `page_id` is showing review `review_id` and is
        there now. The address a move waiting for it names, once, else None. A
        page that took a move stays in `viewers`, `moving` to that review, until
        the page loaded there announces itself or it polls again; a move queued
        for it meanwhile goes to the page that lands."""
        now = time.monotonic()
        with self.lock:
            if now - self.pruned_at > VIEWER_KEEP_SECONDS / 4:
                self.pruned_at = now
                for key in [k for k, v in self.viewers.items()
                            if not v.get("open") and now - v["beat"] > VIEWER_KEEP_SECONDS]:
                    del self.viewers[key]
            viewer = self.viewers.get(page_id)
            landed = viewer is None or viewer["moving"] is not None
            if viewer is None:
                viewer = self.viewers[page_id] = {"move": None, "moving": None, "open": 0}
                viewer["move"] = self.settle_landing(page_id, review_id, now)
            viewer["moving"] = None
            viewer["review"] = review_id
            viewer["beat"] = now
            move = viewer["move"]
            if move is not None:
                viewer["move"] = None
                viewer["moving"] = move[2]
                viewer["review"] = move[2]
                self.taken.add(move[1])
        if move is not None or landed:
            self.tell_moved()
        return None if move is None else move[0]

    def hold_page(self, page_id, review_id, change):
        """Count a request the page holds open: a page with one is live however
        long ago it asked."""
        with self.lock:
            viewer = self.viewers.get(page_id)
            new = viewer is None
            if new:
                if change < 0:
                    return
                viewer = self.viewers[page_id] = {"move": None, "moving": None, "open": 0}
                viewer["move"] = self.settle_landing(page_id, review_id, time.monotonic())
                viewer["review"] = review_id
            viewer["open"] = max(0, viewer.get("open", 0) + change)
            viewer["beat"] = time.monotonic()
        if new:
            self.tell_moved()

    def drop_page(self, page_id):
        """Forget the page `page_id` unless it holds another request or is on
        its way to a review, so no new review waits for it."""
        with self.lock:
            viewer = self.viewers.get(page_id)
            if viewer is None or viewer.get("open") or viewer["moving"] is not None:
                return
            del self.viewers[page_id]
        self.tell_moved()

    @staticmethod
    def is_live(viewer, now):
        return bool(viewer.get("open")) or now - viewer["beat"] <= LIVE_SECONDS

    def tell_moved(self):
        """Release an arrival that waits for pages to take or land a move."""
        with self.moved:
            self.moves += 1
            self.moved.notify_all()
        if self.httpd is not None and self.httpd.hub.arrivals:
            self.httpd.call(self.check_arrivals)

    def check_arrivals(self):
        for held in list(self.httpd.hub.arrivals):
            held.check()

    def offer_moves(self):
        """Have every page that holds a request look for the move queued for it."""
        for held in list(self.httpd.hub.live):
            viewer = self.viewers.get(held.page_id)
            if viewer is not None and viewer["move"] is not None:
                held.check_others()

    def settle_landing(self, page_id, review_id, now):
        """Record that a page just loaded review `review_id`; the move queued for
        the page that was on its way there, if one is, and the entry of that
        page is dropped."""
        self.landings.append((now, review_id))
        for key, viewer in self.viewers.items():
            if key != page_id and viewer["moving"] == review_id and self.is_live(viewer, now):
                del self.viewers[key]
                return viewer["move"]
        return None

    def leaves_for(self, review_id, documents, reading=False):
        """Whether a page showing review `review_id` moves to a review listing
        `documents`: its review is closed or gone, or lists one of them. A page
        of a review that asks for an answer moves to a page to read (`reading`)
        only once its review is over with no next version to come."""
        path = reviewlib.review_dir(self.vault) / f"{review_id}.request.json"
        ended = reviewlib.has_ended(path)
        request = reviewlib.read_json(path)
        if reading and request is not None and not reviewlib.is_read_only(request):
            return ended and reviewlib.next_version(path, request) is None
        if ended:
            return True
        return request is not None and bool(documents & set(reviewlib.request_files(request)))

    def count_arrived(self, started, review_id, picked):
        """How many of the pages that took a move are accounted for: pages that
        loaded review `review_id` since `started`, pages of `picked` that polled
        their old review again (a page that stays) and moves a newer review
        took over."""
        with self.lock:
            landed = sum(1 for at, landed_on in self.landings if landed_on == review_id and at >= started)
            stayed = sum(1 for page_id, ticket in picked
                         if ticket in self.superseded or (page_id in self.viewers and self.viewers[page_id]["moving"] is None))
        return landed + stayed

    def collect_waiting(self, told):
        """The tickets of `told` (page id to ticket) whose move is still on offer
        to a page that is there."""
        now = time.monotonic()
        with self.lock:
            offered = {v["move"][1] for v in self.viewers.values()
                       if v["move"] is not None and self.is_live(v, now)}
            return [ticket for ticket in told.values()
                    if ticket in offered and ticket not in self.taken and ticket not in self.superseded]

    def arrive(self, review_id):
        """`(moved, here)` once the open review `review_id` has been offered to
        the live pages. A live page whose review is closed, gone or lists one of
        the review's documents is given the review's address once; a page that is
        on its way to another review gets it queued, the newest address winning.
        `moved` counts the pages that took it and then showed up: on the review,
        or again on the old one when the page stays; a page that takes it and
        vanishes, or does not poll within `MOVE_WAIT_SECONDS`, is not counted.
        `here` counts the live pages already showing the review or on their way
        to it."""
        arrival = self.begin_arrival(review_id)
        try:
            while not self.halted.is_set():
                seen = self.moves
                left = arrival["deadline"] - time.monotonic()
                if self.step_arrival(arrival) or left <= 0:
                    break
                with self.moved:
                    self.moved.wait_for(lambda: self.moves != seen or self.halted.is_set(), left)
            return self.count_arrival(arrival)
        finally:
            self.end_arrival(arrival)

    def begin_arrival(self, review_id):
        """Queue the move to review `review_id` for the live pages it is for and
        offer it to those holding a request."""
        request_path, request = self.open_review(review_id)
        address = self.bar_address(review_id)
        documents = set(reviewlib.request_files(request))
        reading = reviewlib.is_read_only(request)
        here, told = 0, {}
        started = time.monotonic()
        with self.lock:
            for page_id, viewer in self.viewers.items():
                if not self.is_live(viewer, started):
                    continue
                if viewer["moving"] == review_id or (viewer["moving"] is None and viewer["review"] == review_id):
                    here += 1
                    continue
                if viewer["move"] is not None and viewer["moving"] is None:
                    continue
                if self.leaves_for(viewer["review"], documents, reading):
                    if viewer["move"] is not None:
                        self.superseded.add(viewer["move"][1])
                    ticket = next(self.tickets)
                    viewer["move"] = (address, ticket, review_id)
                    told[page_id] = ticket
        if told and self.httpd is not None:
            if self.httpd.is_own_thread():
                self.offer_moves()
            else:
                self.httpd.call(self.offer_moves)
        return {"review": review_id, "told": told, "here": here, "started": started,
                "deadline": started + MOVE_WAIT_SECONDS}

    def step_arrival(self, arrival):
        """Whether every page given the move has taken it and shown up, so there
        is nothing more to wait for."""
        told = arrival["told"]
        if self.collect_waiting(told):
            return False
        with self.lock:
            picked = [(page_id, ticket) for page_id, ticket in told.items()
                      if ticket in self.taken or ticket in self.superseded]
        return not picked or self.count_arrived(arrival["started"], arrival["review"], picked) >= len(picked)

    def count_arrival(self, arrival):
        with self.lock:
            picked = [(page_id, ticket) for page_id, ticket in arrival["told"].items()
                      if ticket in self.taken or ticket in self.superseded]
        found = self.count_arrived(arrival["started"], arrival["review"], picked) if picked else 0
        return min(len(picked), found), arrival["here"]

    def end_arrival(self, arrival):
        told = arrival["told"]
        with self.lock:
            self.taken.difference_update(told.values())
            self.superseded.difference_update(told.values())
            for page_id, ticket in told.items():
                viewer = self.viewers.get(page_id)
                if viewer is not None and viewer["move"] is not None and viewer["move"][1] == ticket:
                    viewer["move"] = None

    def count_connection(self, change):
        with self.lock:
            self.connections += change
            post = self.httpd is not None and not self.idle_posted
            if post:
                self.idle_posted = True
        if post:
            self.httpd.call(self.arm_idle)

    @contextlib.contextmanager
    def count_request(self):
        """Count one ordinary request as in flight while the block runs; a
        stream or a long poll is not one, since it stays open for as long as a
        page is shown."""
        with self.lock:
            self.requests += 1
        try:
            yield
        finally:
            with self.lock:
                self.requests -= 1

    def watch_code(self, paths, interval=CODE_TICK_SECONDS, restart=None, baseline=None):
        """Start a thread that calls `restart` (by default `respawn`) once the
        contents of `paths` differ from `baseline` (what they are now when not
        given), at a moment when no ordinary request is in flight. The thread
        sleeps until a folder of `paths` changes, and the contents are read only
        when a size or a time differs from the last read. A change is acted on
        once no size or time of `paths` moves for `CODE_SETTLE_SECONDS`. A
        Python file that does not compile restarts nothing, and is looked at
        again after its next change. `interval` is the pause before a restart
        held back, by a file still being written or a request in flight, is
        tried again."""
        restart = restart or self.respawn
        if baseline is None:
            baseline = read_code_signature(paths)
        folders = self.code_folders = dirwatch.FolderWatch()
        parents = sorted({dirwatch.folder_key(Path(path).resolve().parent) for path in paths})
        files = {(dirwatch.folder_key(Path(path).resolve().parent), os.path.normcase(Path(path).name))
                 for path in paths}
        # A folder of code inside another is covered by the other's tree, so an update can replace it.
        # Writes beside these folders wake nothing.
        tops = [folder for folder in parents
                if not any(folder.startswith(other + os.sep) for other in parents)]

        # The entry of each of those in the folder above it, watched alone, tells of one removed
        # and made again.
        entries = {(dirwatch.folder_key(Path(folder).parent), os.path.normcase(Path(folder).name)):
                   next(top for top in tops if folder == top or folder.startswith(top + os.sep))
                   for folder in parents}

        def watch_folders():
            for folder in tops:
                folders.add(os.path.dirname(folder))
            for folder in tops:
                folders.add(folder, tree=True)
            for folder in parents:
                folders.add(folder)

        def is_code(changes):
            found = False
            for folder, name in changes:
                entry = None if name is None else (folder, os.path.normcase(name))
                if entry in entries:
                    top = entries[entry]
                    for held in parents:
                        if held == top or held.startswith(top + os.sep):
                            folders.remove(held)
                found = found or entry is None or entry in entries or entry in files
            return found

        watch_folders()
        read = None

        def look():
            """Restart when the code differs; True while a request holds it back."""
            nonlocal baseline, read
            stamp = read_code_stamp(paths)
            if stamp == read:
                return False
            signature = read_code_signature(paths)
            if signature == baseline:
                read = stamp
                return False
            if self.halted.wait(CODE_SETTLE_SECONDS) or read_code_stamp(paths) != stamp:
                return True
            if not check_syntax(paths):
                baseline, read = signature, stamp
                return False
            with self.lock:
                idle = self.requests == 0
            if not idle:
                return True
            try:
                restart()
            except Exception as error:  # noqa: BLE001
                self.log(f"the service could not restart on its new code ({error})")
            baseline, read = signature, stamp
            return False

        held = None  # None until the first look

        def take_code_changes():
            nonlocal held
            if held is not None:
                changes = folders.wait(interval if held else None)
                if folders.closed or self.halted.is_set() or not (held or is_code(changes)):
                    return
                watch_folders()
            held = look()

        self.code_watch = threading.Thread(target=dirwatch.keep_watching, args=(folders, take_code_changes, self.log),
                                          daemon=True)
        self.code_watch.start()

    def respawn(self):
        """Free the port, then start `compass review --serve` on it again in
        the project; the secret stays in `serve.json`. Does nothing the second
        time, after the service was stopped, or when the new code does not
        import."""
        with self.lock:
            if self.respawned or self.stopped:
                return
            port = self.port
        if not imports_cleanly():
            return
        with self.lock:
            if self.respawned or self.stopped:
                return
            self.respawned = True
        self.stop()
        project = self.vault.resolve().parent
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project)}
        record = launchguard.find_launch_record()
        if record:
            env["COMPASS_NO_LAUNCH"] = record
        spawn_service([sys.executable, str(COMPASS_SCRIPT), "review", "--serve", "--port", str(port)],
                      cwd=project, env=env)

    def bind(self):
        """Take the project's port (see the module's words on ports) and write
        `serve.json`."""
        with self.lock:
            if self.httpd is not None:
                return
            first = self.port
            own, others = None, set()
            held = read_own_info(self.vault)
            if held is None and (read_info(self.vault) or {}).get("secret") == self.secret:
                # The file is another project's, which its service did not say when this one was made.
                self.secret = secrets.token_urlsafe(32)
            if first == default_port() or (held is not None and first == held["port"]):
                own = held["port"] if held else None
                mine = str(self.vault.resolve())
                others = {port for vault, port in read_reserved_ports().items() if vault != mine}
            listener, last = self.take_held_port(own)
            searched = range(first, min(first + PORT_TRIES, 65536))
            for candidate in sorted(searched, key=others.__contains__) if listener is None else ():
                try:
                    listener = open_listener(candidate)
                    break
                except OSError as error:
                    last = error
            if listener is None:
                raise OSError(f"no free port from {first} upward ({last})")
            self.port = listener.getsockname()[1]
            info = {"port": self.port, "pid": os.getpid(), "secret": self.secret}
            try:
                write_info(self.vault, info)
            except OSError:
                listener.close()
                raise
            # Without the file, only `serve.json` names this service.
            with contextlib.suppress(OSError):
                write_ports(build_python_info_path(self.vault), {"vault": str(self.vault.resolve()), **info})
            reserve_port(self.vault, self.port)
            self.httpd = reviewloop.Loop(listener, self.on_request, self.on_refuse, REQUEST_SECONDS, MAX_BODY,
                                         log=self.log)
            self.httpd.hub = Hub(self.httpd)

    def take_held_port(self, port):
        """`(socket, error)`: a socket listening on `port`, tried for
        `HELD_PORT_SECONDS`, or None with the last refusal; both None with no
        port to take."""
        if port is None:
            return None, None
        deadline = time.monotonic() + HELD_PORT_SECONDS
        while True:
            try:
                return open_listener(port), None
            except OSError as error:
                if time.monotonic() >= deadline:
                    return None, error
                time.sleep(0.2)

    def start(self):
        """Bind and serve on background threads; returns once listening."""
        self.bind()
        self.begin()
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def serve_forever(self):
        """Bind and serve on this thread until stopped."""
        self.bind()
        self.begin()
        try:
            self.loop()
        finally:
            self.stop()

    def begin(self):
        with self.lock:
            if self.begun:
                return
            self.begun = True
        hub = self.httpd.hub
        hub.watch = dirwatch.FolderWatch()
        hub.home = dirwatch.folder_key(reviewlib.review_dir(self.vault))
        self.watch_reviews(hub)
        self.index_held = reviewindex.ReviewIndex(self.vault, lazy=True)
        hub.told_version = self.index_held.version
        threading.Thread(target=self.watch_files, args=(hub,), daemon=True).start()
        self.httpd.call(self.build_index)

    def build_index(self):
        """Read the reviews in slices between the requests the loop serves."""
        if self.index().step(BUILD_SECONDS):
            self.tell_news()
            self.schedule()
            if self.on_ready is not None:
                index = self.index()
                named = (name_review(index.requests[rid]) for rid in sorted(index.open))
                # Printed apart from the loop: a pipe no one reads would stall it.
                threading.Thread(target=self.on_ready, args=([one for one in named if one],), daemon=True).start()
        else:
            self.tell_news()
            self.httpd.after(0, self.build_index)

    def watch_files(self, hub):
        """Sleep until watched files change and hand their names to the loop."""
        dirwatch.keep_watching(hub.watch, partial(self.take_changes, hub), self.log)

    def take_changes(self, hub):
        """Wait for the next changes and hand them to the loop as one."""
        changes = hub.watch.wait(None)
        if not changes:
            return
        # A write of several files ends before its changes are gathered.
        with self.writing:
            pass
        limit = time.monotonic() + SETTLE_LIMIT_SECONDS
        home = dirwatch.folder_key(reviewlib.review_dir(self.vault))
        while time.monotonic() < limit:
            # The files of the review folder are replaced whole, so their
            # names are passed on as they are; a page folder's file may
            # still be half written, and settles first.
            page_changed = any(folder != home for folder, _ in changes)
            more = hub.watch.wait(SETTLE_SECONDS if page_changed else 0)
            if not more:
                break
            changes += more
        changes = [(folder, name) for folder, name in changes
                   if folder != home or name is None or not name.endswith((".lock", ".tmp"))]
        if changes:
            hub.loop.call(self.on_files, changes)

    def log(self, message):
        """Write one line of the service's log to stderr and to
        `<vault>/tmp/review-service.log`, which a service started with no output
        keeps."""
        with contextlib.suppress(OSError, ValueError, AttributeError):
            sys.stderr.write(f"compass review: {message}\n")
        path = reviewlib.review_dir(self.vault).parent / LOG_NAME
        line = f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {message}\n".encode("utf-8", "replace")
        with self.log_lock:
            rotate_log(path, len(line))
            with contextlib.suppress(OSError):
                with open(path, "ab") as lines:
                    lines.write(line)

    def on_request(self, connection, request):
        Handler(self, connection, request).handle()

    def on_refuse(self, connection, status):
        data = json.dumps({"error": "the request cannot be read"}).encode("utf-8")
        connection.write(response_head(status, [("Content-Type", "application/json"),
                                                ("Content-Length", len(data))]) + data)

    def on_files(self, changes):
        """Send what the changed files mean to the requests waiting on them."""
        index = self.index()
        hub = self.httpd.hub
        home = dirwatch.folder_key(index.directory)
        names, pages, rescan = set(), set(), False
        for folder, name in changes:
            if folder is None or (folder == home and name is None):
                rescan = True
            elif folder == home:
                names.add(name)
            else:
                pages.add((folder, None if name is None else os.path.normcase(name)))
        if names:
            index.update(names)
        if rescan:
            self.watch_reviews(hub)
            index.synced = reviewindex.UNSETTLED
            index.sync()
            pages |= {(folder, None) for folder, _ in hub.pages}
        for folder in {folder for folder, name in pages if name is None}:
            self.rewatch(folder)
        self.tell_news(pages, set(hub.reviews) if rescan else set())

    def rewatch(self, folder, told=False):
        """Watch the folder of an open page again after it was removed, trying
        every second until it is made again; with `told` its pages then look."""
        hub = self.httpd.hub
        if not any(held == folder for held, _ in hub.pages):
            return
        if not hub.watch.add(folder):
            self.httpd.after(REWATCH_SECONDS, partial(self.rewatch, folder, True))
        elif told:
            self.tell_news({(folder, None)})

    def tell_news(self, pages=(), also=()):
        """Have every request that waits on a review judged since the last
        call, on one of the page files `pages` or on the waiting list look."""
        index = self.index()
        hub = self.httpd.hub
        judged = index.take() | set(also)
        waiting_changed = index.version != hub.told_version
        hub.told_version = index.version
        if not (judged or pages or waiting_changed):
            return
        told = set()
        for review_id in judged:
            told |= hub.reviews.get(review_id, set())
        for folder, name in pages:
            if name is not None:
                told |= hub.pages.get((folder, name), set())
                continue
            for key, holders in hub.pages.items():
                if key[0] == folder:
                    told |= holders
        for held in told:
            held.check()
        if waiting_changed:
            self.tell_waiting(hub.live - told)
        with self.lock:
            gone = judged - index.open if index.ready else set()
            self.forget_pages(gone.__contains__)
        self.schedule()

    def tell_waiting(self, requests):
        """Tell every bar of `requests` what the waiting list gained and lost.
        Bars that saw the same version get the same bytes, built once, and every
        one is written before any connection is closed."""
        since, frames, written = {}, {}, []
        index = self.index()
        for held in list(requests):
            viewer = self.viewers.get(held.page_id)
            if held.seen is None or (viewer is not None and viewer["move"] is not None):
                held.check_others()
                continue
            if held.seen not in since:
                since[held.seen] = self.find_waiting_change(held.seen)
            change = since[held.seen]
            if change is None:
                continue
            added, removed, reset, mentioned = change
            if held.review_id in mentioned:
                held.check_others()
                continue
            key = held.seen, held.review_id in index.waiting
            if key not in frames:
                frames[key] = build_json_answer({"move": None, "waiting": {
                    "seen": index.version, "reset": reset, "count": len(index.waiting) - key[1],
                    "add": added, "remove": removed}})
            held.connection.write(frames[key])
            written.append(held)
        for held in written:
            held.finish()

    def schedule(self):
        """Set the timer of the next review that ends by age, and the idle one."""
        hub = self.httpd.hub
        index = self.index()
        due = min(index.ends.values(), default=None)
        if due != hub.age_due:
            if hub.age_timer is not None:
                hub.age_timer.cancel()
            hub.age_due = due
            hub.age_timer = None if due is None else self.httpd.after(max(0, due - time.time()) + 0.01, self.age)
        self.arm_idle()

    def age(self):
        index = self.index()
        hub = self.httpd.hub
        hub.age_due = None
        hub.age_timer = None
        index.refresh([rid for rid, end in index.ends.items() if end <= time.time()])
        self.tell_news()

    def arm_idle(self):
        """Run the idle timer while, and only while, no page is connected and no
        review is open; a service with no page connected also gives its unused
        memory back, once."""
        self.idle_posted = False
        if self.stopped:
            return
        hub = self.httpd.hub
        if not self.index().ready:
            return
        if self.trims and not self.connections and hub.trim_timer is None:
            hub.trim_timer = self.httpd.after(TRIM_SECONDS, self.trim)
        if self.idle_seconds is None:
            return
        if self.is_busy():
            if hub.idle_timer is not None:
                hub.idle_timer.cancel()
                hub.idle_timer = None
        elif hub.idle_timer is None:
            hub.idle_timer = self.httpd.after(self.idle_seconds, self.idle_out)

    def trim(self):
        self.httpd.hub.trim_timer = None
        dirwatch.give_back_memory()

    def idle_out(self):
        self.httpd.hub.idle_timer = None
        if self.is_busy():
            return
        threading.Thread(target=self.stop, daemon=True).start()

    def loop(self):
        """Serve, asleep in the poll between events, until stopped."""
        with self.lock:
            if self.stopped:
                return
            self.entered = True
        self.httpd.run()

    def stop(self):
        with self.lock:
            if self.stopped:
                return
            self.stopped = True
            entered = self.entered
            httpd = self.httpd
        self.halted.set()
        with self.moved:
            self.moved.notify_all()
        if self.code_folders is not None:
            self.code_folders.close()
        if httpd is not None:
            if httpd.hub.watch is not None:
                httpd.hub.watch.close()
            httpd.stop()
            if not entered:
                httpd.close()
            elif not httpd.is_own_thread():
                httpd.ended.wait(STOP_SECONDS)
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(5)

    def is_busy(self):
        """Whether a page is connected or a review of the vault is open."""
        with self.lock:
            if self.connections > 0:
                return True
        self.catch_up()
        index = self.index()
        index.finish()
        return bool(index.open)


def list_code_files():
    """The files a running service is stale without: this module, the review
    library, the loop, the index, the page's files, the folder watch, the launch guard, the
    process helper, the review surfaces it imports and the four layer files."""
    here = Path(__file__).resolve()
    surfaces = [Path(module.__file__).resolve() for module in (web, obsidian, vscode)]
    return [here, here.with_name("reviewlib.py"), here.with_name("reviewloop.py"), here.with_name("reviewindex.py"),
            here.with_name("reviewfiles.py"),
            here.with_name("dirwatch.py"), here.with_name("launchguard.py"), here.with_name("proctree.py"),
            *surfaces, MACHINE_FILE, LAYER_FILE, WIDGETS_FILE, CHARACTER_FILE]


def read_code_signature(paths):
    """A digest of the contents of `paths`, each framed by its own length so
    text moved from one file to the next changes it; a file that cannot be read
    counts as absent."""
    digest = hashlib.sha256()
    for path in paths:
        try:
            data = Path(path).read_bytes()
        except OSError:
            data = None
        digest.update(b"-" if data is None else b"+%d:" % len(data))
        digest.update(data or b"")
    return digest.hexdigest()


def read_code_stamp(paths):
    """The size and time of each of `paths`, None for one that is not there."""
    found = []
    for path in paths:
        try:
            stat = os.stat(path)
        except OSError:
            found.append(None)
        else:
            found.append((stat.st_size, stat.st_mtime_ns))
    return found


def imports_cleanly():
    """Whether a fresh interpreter imports this module from its folder, so a
    restart onto the code on disk starts."""
    try:
        done = subprocess.run([sys.executable, "-c", "import reviewserve"], cwd=Path(__file__).resolve().parent,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=IMPORT_CHECK_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def check_syntax(paths):
    """Whether every Python file of `paths` that exists compiles."""
    for path in paths:
        if Path(path).suffix != ".py":
            continue
        try:
            compile(Path(path).read_bytes(), str(path), "exec")
        except (OSError, SyntaxError, ValueError):
            return False
    return True


def take_file_lock(handle):
    """Lock the first byte of the open file `handle` without waiting; OSError
    when another handle holds it."""
    if sys.platform == "win32":
        import msvcrt
        os.lseek(handle, 0, os.SEEK_SET)
        msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def free_file_lock(handle):
    if sys.platform == "win32":
        import msvcrt
        os.lseek(handle, 0, os.SEEK_SET)
        msvcrt.locking(handle, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_UN)


@contextlib.contextmanager
def hold_file_lock(path, seconds):
    """Hold the operating system's lock on the file `path`, made when absent;
    OSError when another holder keeps it for `seconds`. The lock ends with the
    holder's process, so the file a dead holder leaves is free to take."""
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + seconds
    handle = os.open(path, os.O_CREAT | os.O_RDWR)
    try:
        while True:
            try:
                take_file_lock(handle)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise OSError(f"another process holds {path.name}")
                time.sleep(0.05)
        try:
            yield
        finally:
            with contextlib.suppress(OSError):
                free_file_lock(handle)
    finally:
        os.close(handle)


def hold_start_lock(compass_vault):
    """Hold `serve.lock` while a start decides and binds."""
    return hold_file_lock(reviewlib.review_dir(compass_vault) / LOCK_NAME, LOCK_SECONDS)


def probe_service(info):
    """Whether the service `info` names answers and proves it holds the secret."""
    return ask_service_challenge(info) is not None


def ask_service_challenge(info):
    """The one-time challenge the service `info` names hands out with its proof
    that it holds the secret: None when it does not prove that, "" when it does
    and hands out no challenge."""
    return ping_service(info)[1]


def wait_for_service(info, seconds, is_ours, ping_past_end=True, takes_fixed=False):
    """`(state, challenge)` of the service `info` names. `PROVED`, with its
    challenge, once it proves the secret. `SILENT` when its process runs,
    `is_ours(info, answered)` holds and no proof came within `seconds`; `answered`
    says whether the last ping got any answer. `ABSENT` when the process has
    ended, or runs and is not that service. Without `ping_past_end`, a ping ends
    with the wait, or after `SHORT_PING_SECONDS` when less than that is left, so
    the limit of the wait is `seconds` plus about 1.2 s: one pause between pings
    and one short ping. `takes_fixed` is as `ping_service` takes it."""
    deadline = time.monotonic() + seconds
    while reviewpost.is_alive(info["pid"]):
        left = PROBE_SECONDS if ping_past_end else deadline - time.monotonic()
        answered, challenge = ping_service(info, min(PROBE_SECONDS, max(SHORT_PING_SECONDS, left)), takes_fixed)
        if challenge is not None:
            return PROVED, challenge
        if not is_ours(info, answered):
            break
        if time.monotonic() > deadline:
            return SILENT, None
        time.sleep(0.2)
    return ABSENT, None


def ping_service(info, timeout=PROBE_SECONDS, takes_fixed=False):
    """`(answered, challenge)` of one `/ping` of the service `info` names:
    whether any answer came, and the challenge as `ask_service_challenge` gives
    it. With `takes_fixed` the proof of an older release, which takes no nonce
    and gives no challenge, counts too: any program that once asked the service
    can repeat it, so a caller asks for it only while the process of `info` runs."""
    import http.client

    nonce = secrets.token_hex(32)
    connection = http.client.HTTPConnection(HOST, info["port"], timeout=timeout)
    try:
        connection.request("GET", f"/ping?nonce={nonce}")
        response = connection.getresponse()
        body = json.loads(response.read())
    except OSError:
        return False, None
    except (ValueError, http.client.HTTPException):
        return True, None
    finally:
        connection.close()
    if not (response.status == 200 and isinstance(body, dict) and body.get("service") == SERVICE_NAME
            and isinstance(body.get("proof"), str)):
        return True, None
    given = body["proof"].encode("utf-8")
    if takes_fixed and hmac.compare_digest(given, compute_fixed_proof(info["secret"]).encode("utf-8")):
        return True, ""
    if not hmac.compare_digest(given, ping_proof(info["secret"], nonce).encode("utf-8")):
        return True, None
    challenge = body.get("challenge")
    return True, challenge if isinstance(challenge, str) and _NONCE.fullmatch(challenge) else ""


def post_call(info, name, fields, challenge, timeout):
    """`(status, body)` of the `POST /<name>` of `fields` to the service `info`
    names, proved over `challenge`; None when the service does not answer. The
    connection of an `attach` with no answer is reset, so a service that has not
    read it yet never acts on it; every other call stays for the service to
    read."""
    import http.client

    body = json.dumps(fields).encode("utf-8")
    headers = {"Origin": f"http://{HOST}:{info['port']}", "Content-Type": "application/json",
               reviewpost.CHALLENGE_HEADER: challenge,
               reviewpost.PROOF_HEADER: reviewpost.prove_call(info["secret"], name, info["port"], challenge, body)}
    connection = http.client.HTTPConnection(HOST, info["port"], timeout=timeout)
    try:
        connection.request("POST", f"/{name}", body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    except (OSError, http.client.HTTPException):
        if name == "attach" and connection.sock is not None:
            # `struct linger`, on with no time to linger.
            linger = struct.pack("HH" if sys.platform == "win32" else "ii", 1, 0)
            with contextlib.suppress(OSError):
                connection.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
        return None
    finally:
        connection.close()


def read_call_answer(info, name, fields, timeout):
    """The JSON object the service `info` names answers the call `name` with, or
    None when it does not prove it holds the secret, does not answer or
    refuses."""
    challenge = ask_service_challenge(info)
    answered = post_call(info, name, fields, challenge, timeout) if challenge else None
    if answered is None or answered[0] != 200:
        return None
    try:
        answer = json.loads(answered[1])
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None


def rotate_log(path, added):
    """Move the log at `path` to `<name>.1`, over any former one, when `added`
    more bytes would take it past `LOG_BYTES`. A log that cannot be moved stays
    where it is."""
    with contextlib.suppress(OSError):
        size = path.stat().st_size
        if size and size + added > LOG_BYTES:
            os.replace(path, path.with_name(path.name + ".1"))


def default_port():
    """The first port a start tries: `COMPASS_REVIEW_PORT` when it holds a
    port number from 1 to 65535, else DEFAULT_PORT."""
    value = os.environ.get(PORT_VARIABLE, "").strip()
    if value.isdigit() and 1 <= int(value) <= 65535:
        return int(value)
    return DEFAULT_PORT


def find_running(compass_vault, takes_fixed=False):
    """`serve.json` of the project's own service when it answers, else None. A
    service whose process has ended is not asked: a connection to its port is
    refused only after about two seconds on Windows. `takes_fixed` is as
    `ping_service` takes it: a caller that tells of the service and hands it no
    work asks for it."""
    info = read_own_info(compass_vault)
    if info is None or not reviewpost.is_alive(info["pid"]):
        return None
    return info if ping_service(info, takes_fixed=takes_fixed)[1] is not None else None


def name_review(request):
    """`(review id, title)` of a request, or None when it carries no usable
    id; a review with no title is named by its first document. A title is one
    line with no double quote."""
    review_id = request.get("id")
    if not isinstance(review_id, str) or not _ID.fullmatch(review_id):
        return None
    title = request.get("title")
    if not isinstance(title, str) or not title.strip():
        files = reviewlib.request_files(request)
        title = files[0] if files else review_id
    return review_id, " ".join(title.replace('"', "'").split())


def list_open_reviews(compass_vault):
    """`name_review` of each open review of the vault."""
    directory = reviewlib.review_dir(compass_vault)
    found = []
    for path in sorted(directory.glob("*.request.json")):
        request = reviewlib.read_json(path)
        if request is None or reviewlib.has_ended(path, request):
            continue
        named = name_review(request)
        if named is not None:
            found.append(named)
    return found


def announce(compass_vault, info):
    """Print the service's address and, for each open review, its id, title and
    the address of its review bar: the address a human opens."""
    print(f"http://{HOST}:{info['port']}", flush=True)
    print_reviews(list_open_reviews(compass_vault), info)


def print_reviews(reviews, info):
    """Print the line of each of `reviews`, `(review id, title)`."""
    for review_id, title in reviews:
        print(f'{review_id} "{title}": http://{HOST}:{info["port"]}/r/{review_id}/{token_for(info["secret"], review_id)}',
              flush=True)


def run_foreground(compass_vault, port):
    """`compass review --serve`: serve in this process until stopped. A start that
    finds a running service starts nothing and prints its addresses."""
    service = Service(compass_vault, port=port)
    try:
        with hold_start_lock(compass_vault):
            running = find_running(compass_vault)
            if running is None:
                service.bind()
    except OSError as error:
        sys.stderr.write(f"compass review: {error}\n")
        return 1
    if running is not None:
        announce(compass_vault, running)
        return 0
    info = {"port": service.port, "secret": service.secret}
    print(f"http://{HOST}:{service.port}", flush=True)
    service.on_ready = lambda reviews: print_reviews(reviews, info)
    service.trims = True
    service.watch_code(list_code_files(), baseline=LOADED_SIGNATURE)
    try:
        service.serve_forever()
    except KeyboardInterrupt:
        service.stop()
    if service.code_watch is not None:
        service.code_watch.join(CODE_WATCH_JOIN_SECONDS)
    return 0


def spawn_service(argv, cwd=None, env=None):
    """Start `argv` as a process of its own with no input or output, in `cwd`
    with the environment `env` when given. On Windows it leaves the starter's
    job first, so a starter whose job ends its processes on close does not take
    the service with it; a job that refuses breakaway keeps the child."""
    options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                   cwd=cwd, env=env)
    kwargs = proctree.popen_kwargs()
    if sys.platform == "win32":
        try:
            return subprocess.Popen(argv, creationflags=kwargs["creationflags"] | CREATE_BREAKAWAY_FROM_JOB, **options)
        except OSError:
            pass
    return subprocess.Popen(argv, **options, **kwargs)


def is_under_temporary_folder(path):
    """Whether `path`, once resolved, lies inside the system's temporary
    folder, where a test keeps the project it builds."""
    try:
        return Path(path).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    except (OSError, ValueError):
        return False


def build_service_environment(compass_vault, project):
    """The environment of a Python service started for the project
    `compass_vault`: this process's own, without `COMPASS_REVIEW_SERVICE`, so
    the service's own restart serves in its process. `COMPASS_NO_LAUNCH` (the
    test suite's switch that turns every launch off) is set to this process's
    launch record for a project under the temporary folder, and removed for any
    other."""
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project)}
    env.pop(reviewmachine.SWITCH, None)
    record = launchguard.find_launch_record()
    if not is_under_temporary_folder(compass_vault):
        env.pop("COMPASS_NO_LAUNCH", None)
    elif record:
        env["COMPASS_NO_LAUNCH"] = record
    return env


def start_detached(compass_vault, port):
    """`serve.json` of the project's service, started in a background process
    when none answers; None when it did not start in time."""
    running = find_running(compass_vault)
    if running is not None:
        return running
    project = Path(compass_vault).resolve().parent
    child = spawn_service([sys.executable, str(COMPASS_SCRIPT), "review", "--serve", "--port", str(port)],
                          cwd=project, env=build_service_environment(compass_vault, project))
    deadline = time.monotonic() + DETACH_SECONDS
    while running is None and time.monotonic() < deadline:
        running = find_running(compass_vault)
        if running is None:
            if child.poll() not in (None, 0):
                break
            time.sleep(0.05)
    return running


def run_detached(compass_vault, port):
    """`compass review --serve --detach`: start the service in a background
    process and return once it answers."""
    running = start_detached(compass_vault, port)
    if running is None:
        sys.stderr.write("compass review: the service did not start\n")
        return 1
    announce(compass_vault, running)
    return 0


def service_address(info):
    """The address `http://127.0.0.1:<port>` of the service `info` names."""
    return f"http://{HOST}:{info['port']}"


def default_markdown_editor(record):
    """The program that opens `record` when `markdown_editor` names none:
    Obsidian when an Obsidian vault holds it, else VS Code when its `code`
    command is on the PATH, else the system's own app for the file."""
    if obsidian.find_obsidian_vault(record) is not None:
        return "obsidian"
    return "vscode" if shutil.which("code") else "system"


def editor_launch(compass_vault, record):
    """`(kind, target)` for `launch_editor`: how to open `record`, a Markdown
    file, in the editor `markdown_editor` names in the vault's
    `meta/plugin.yaml` (else the default). A Refusal when the setting names a
    program the service does not know or one that is not on the PATH."""
    name = reviewlib.markdown_editor(compass_vault) or default_markdown_editor(record)
    if name == "obsidian":
        return "uri", "obsidian://open?" + urlencode({"path": str(record)}, quote_via=quote)
    if name == "vscode":
        command = shutil.which("code")
        if command is None:
            raise Refusal(422, "markdown_editor names vscode, and `code` is not on the PATH")
        return "command", [command, "--reuse-window", str(record)]
    if name == "cursor":
        command = shutil.which("cursor")
        if command is None:
            raise Refusal(422, "markdown_editor names cursor, and `cursor` is not on the PATH")
        return "command", [command, "--reuse-window", str(record)]
    if name == "system":
        return "system", str(record)
    raise Refusal(422, f"markdown_editor names {name}, which is not one of {', '.join(MARKDOWN_EDITORS)}")


class LaunchBlocked(OSError):
    """Nothing was started: launches are turned off in this process
    (`launchguard`)."""


EDITOR_LABELS = {"code": "VS Code", "cursor": "Cursor"}


def name_editor(kind, target):
    """The name the page shows for the editor `launch_editor(kind, target)`
    starts."""
    if kind == "uri":
        return "Obsidian"
    if kind == "command":
        return EDITOR_LABELS.get(Path(str(target[0])).stem.lower(), "your Markdown editor")
    return "your system's Markdown app"


def launch_editor(kind, target):
    """Start the editor: `uri` hands an address to the system's handler,
    `command` runs an argument list, `system` hands a file to the system's own
    app for it. Raises `LaunchBlocked` when launches are turned off and OSError
    when nothing starts."""
    if kind == "command":
        if launchguard.blocked_program(target, f"{kind} {target}"):
            raise LaunchBlocked(LAUNCHES_OFF)
        subprocess.Popen(vscode._command_line(target[0], *target[1:]), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=vscode._no_console())
    elif kind in ("uri", "system"):
        if obsidian.open_uri(target) is False:
            raise LaunchBlocked(LAUNCHES_OFF)
    else:
        raise OSError(f"no way to launch a {kind}")


def arrive(info, review_id):
    """How many live pages of the service `info` names took the address of the
    open review `review_id` or already show it; 0 when none did or the service
    does not answer."""
    answer = read_call_answer(info, "arrive", {"review": review_id}, MOVE_WAIT_SECONDS + PROBE_SECONDS)
    if answer is None:
        return 0
    return sum(n for n in (answer.get("moved"), answer.get("here")) if type(n) is int)


def request_state(info, review_id):
    """The answer of the service `info` names to a state request for review
    `review_id`, `{"review", "live", "tabs", "pages"}`, or None when the service
    does not answer or refuses."""
    return read_call_answer(info, "state", {"review": review_id}, PROBE_SECONDS)


def stop_running(compass_vault):
    """`compass review --serve --stop`: end the project's service, the one
    `serve.json` names and a Python service recorded beside it, by a proved call
    to `/stop` once a service has proved it holds the secret. "No review service
    is running" is printed only when neither runs; one that runs and does not
    answer, or that takes no such call, is reported with its process, and the
    exit is 1."""
    found = {}
    for info in (read_own_info(compass_vault), reviewmachine.read_python_info(compass_vault)):
        if info is not None:
            found.setdefault(info["port"], info)
    outcomes = [stop_service_of(info) for info in found.values()]
    if all(outcome is None for outcome in outcomes):
        listed = reviewmachine.stop_listed(compass_vault)
        if listed is None:
            print("no review service is running")
        outcomes = [listed]
    return 1 if 1 in outcomes else 0


def stop_service_of(info):
    """Stop the service `info` names and print what was done: 0 when it
    stopped, 1 when it did not, None when no such service runs. An older
    release's service, seen by its fixed proof, opens its `/stop` with the secret
    itself, which is never sent, so its process is named."""
    state, challenge = wait_for_service(info, reviewmachine.SILENT_SECONDS, reviewmachine.may_be_service,
                                        takes_fixed=True)
    if challenge == "":
        sys.stderr.write(f"compass review: the service on port {info['port']} takes no proof of the secret; "
                         f"end process {info['pid']} to stop it\n")
        return 1
    was_service = state == PROVED and reviewmachine._is_service_process(info["pid"])
    answered = post_call(info, "stop", {}, challenge, STOP_ANSWER_SECONDS) if state == PROVED else None
    # The machine's service refuses with these while it changes hands.
    if was_service and answered is not None and answered[0] in (403, 503):
        answered = None
    if answered is None:
        # A service that closed the connection to end takes a moment to do so.
        if state == ABSENT or reviewmachine.wait_for_end(info["pid"], was_service, STOP_SECONDS):
            return None
        sys.stderr.write(f"compass review: the service on port {info['port']}, process {info['pid']}, did not "
                         "answer; it may still be running\n")
        return 1
    if answered[0] != 200:
        sys.stderr.write(f"compass review: the program on port {info['port']} did not accept this project's secret\n")
        return 1
    deadline = time.monotonic() + STOP_SECONDS
    while time.monotonic() < deadline:
        try:
            socket.create_connection((HOST, info["port"]), timeout=0.5).close()
        except OSError:
            break
        time.sleep(0.05)
    print(f"stopped the review service on port {info['port']}")
    return 0


LOADED_SIGNATURE = read_code_signature(list_code_files())
