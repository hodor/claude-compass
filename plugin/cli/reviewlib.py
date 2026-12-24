"""The review protocol between Compass and any visual md interface.

A review is two JSON files in the Compass vault's `tmp/review/`:

- `<id>.request.json`, written here:
  `{"id", "surface", "file", "title", "return", "commit"}`. `surface` names
  the interface the request went to; `file` is the reviewed document's path
  relative to that surface's root, forward slashes. A request for several
  files also carries `files`, `[{"file", "why"}]` in the order given, `why`
  being a one-line reason or null and `files[0].file` equal to `file`;
  `session`, the id of the session that asked (empty when unknown); and
  `project`, the name of the folder holding the vault. `return` asks the
  surface to step aside after the verdict, set when it did not have focus
  as the request was made. `revision` is `true` when an earlier review listed
  a document of the request, and absent otherwise. `read_only` is `true` on a
  page to read (`compass review --read-only`) and absent otherwise; such a
  request carries no `revisable`, no notes carried over from an earlier review
  and no changes record, is answered from the moment it is written, and is
  invisible to the reviews that ask for an answer: it is never their next
  version, never replaces them and never lends them notes (see below). `commit` is the full sha of the git HEAD the
  request was sent at; the changes made during the review are everything that
  differs from it. A document git ignores has no commit of its own, so its
  request still records HEAD and its report simply differs from it in nothing.
- `<id>.verdict.json`, written by the surface on the human's answer:
  `{"id", "file", "verdict": "approved"|"changes", "notes", "at"}`, plus
  three optional lists: `comments`, `{"file", "note"}` entries for notes the
  human left on other files while reviewing, `edited`, the paths of other
  files the human changed, and `files`, `{"file", "read", "note", "verdict"}`
  entries marking each listed file read or unread (`read` a boolean, `note` a
  string or absent). In a several-file review each entry's `verdict` is
  `"approved"` or `"changes"`, that file's own answer, and the top-level
  `verdict` is `"approved"` when every file is approved, else `"changes"`. An
  entry without a `verdict` takes the top-level one.

- `<id>.verdict.<n>.json`, written by the surface when the human answers some
  documents of a several-file review and leaves others open: the same shape
  as `<id>.verdict.json`, its `files` listing only the answered documents,
  each entry also carrying `index`, the document's 0-based position in the
  request's `files`; `<n>` is the lowest `index` it carries and the top-level
  `verdict` is `"approved"` when every entry is approved, else `"changes"`. A
  document is answered once; the request is answered when `<id>.verdict.json`
  exists or the `<n>` files together cover every listed document. A document
  the human has answered is no longer under review.

- `<id>.revision.<i>.<k>.json`, written by the surface when the human changes
  the verdict he sent for the document at position `<i>` while the review is
  open: the same shape as a `<id>.verdict.<n>.json` with one `files` entry,
  whose `index` is `<i>`, plus `revision`, the number `<k>`. `<k>` counts the
  document's revisions from 1; each revision is a new file and no answer or
  revision is ever rewritten or removed, so the files beside a request are the
  whole history of the human's answers. A document's current verdict is its
  highest revision's, else its answer's. A revision of a document that has no
  answer is not taken.

- `<id>.answer.lock`, held for the moment `answer_document` decides which
  files an answer written by the note service calls for and writes them, so
  two clicks at once leave one answer.

- `<id>.verdict.<n>.taken`, `<id>.verdict.taken`, `<id>.revision.<i>.<k>.taken`:
  the empty marker a waiter writes beside an answer or revision once it has
  handed it on, so a later `compass review --wait <id>` takes up the next one.
  A one-file answer to a request without `revisable` gets none: every wait on
  it prints it.

- `<id>.closed`, an empty file written by `compass review --close <id>`: the
  review is closed. Nothing beside the request is removed to close it.
  `--close` writes it only once no document of the review waits on the
  human: a document he has not answered keeps the review open, for as long
  as he leaves it.
  The Finish review button of the review bar writes it through `finish`: it first
  approves every document not yet approved, with an answer or a revision, and
  refuses while Compass works on a send.

- `<id>.moved.<i>`, an empty file written when a newer review lists document
  `<i>` of a several-document review while it is still unanswered there: that
  document is answered in the newer review, and in this one it counts as
  settled with no verdict. The other documents of this review stay open.

A review is open from its request until it closes. Every review closes when
its request file is removed (withdrawn) or `<id>.closed` exists. A request
that is neither revisable nor a page to read also closes once every listed document is
answered (the request is answered). A request with `"revisable": true`, which
`compass review` writes, stays open after every document is answered and
closes once every document of it is answered and either later requests (ids
starting with a later timestamp, the first `STAMP` characters) hold every one
of its documents, or `REVISE_SECONDS` (24 hours) have passed since its newest
answer or revision, timed by that file's `at` when it is an ISO time, else by
the file's modification time, with every answer and send taken by a waiter. A
later request for some of its documents takes those over and leaves the others
with their own state; `compass review` writes `<id>.closed` on sending it when
every other document is approved and taken. While a review is open the human may revise any
verdict he sent, except on a document a later request lists; once it closes
no revision is written. Answers and revisions written before it closed are
handed on after it closes, by the next waiter.

- `<id>.changes.diff`, written here beside the request when the review lists
  a document an earlier review in the vault already listed: `git diff <sha>
  -- <file>` for each listed file whose content differs from the commit its
  own latest earlier review was sent at (`commit` in that request), run from
  the repository top and joined in listed order. A first review, and a file
  that equals what the earlier review showed, add nothing; with nothing to
  add no file is written. It is written before the request, and removing the
  request removes it.

- `<id>.seen`, an empty file written by the surface beside the request when it
  takes the request up. The note service (`compass review --serve`, see
  `reviewserve`) is a surface in this sense: it writes the file on the first
  load of one of the review's pages. Its presence tells `compass review` the
  add-on is loaded and has the request; a request without one after the
  acknowledgement window makes the waiter print one `waiting:` line and keep
  waiting. Removing the request removes it, and
  writing a request removes every `.seen` older than `ORPHAN_SECONDS` (an
  hour) whose request is gone. It does not make the request answered.

- `<id>.owner`, the id of the Claude Code session that asked for the review,
  or that took it over with `--wait` or after its owner was gone.

- `<vault>/tmp/owners/<session id>`, an empty file held while that session may
  own an open review, which its turn hooks look for before they start Python.

- `<id>.waiter.<pid>`, an empty file held by a `compass review --wait` or the
  `compass turn --wake` hook while process `<pid>` waits on the review.

- `<id>.turn`, rewritten when the owning session's turn starts or ends, so
  whatever watches the folder reads the review again. `<id>.woke` names the
  answer a background hook last woke that session for. `<id>.settled`,
  `{"send", "answers"}`, names the newest send and the count of answers that a
  turn of that session finished.

- `<vault>/tmp/turns/<session>.json`, the turn of a session as its hooks
  record it: `{"state": "running"|"woken"|"ended"|"closed", "at",
  "started_at", "prior_started_at", "ended_at", "stopped_at", "pid", "last"}`.
  A turn begins when an idle session starts to run; `stopped_at` marks one that
  ended and left background work running, after which a prompt begins another.

- `<id>.progress.json`, Compass's status of the whole review, written whole by
  `compass review --progress` for a review with no notes file, such as one
  answered with changes whose next version is being prepared: `{"state":
  "working"|"done", "text", "step", "of", "after_send", "after_answers", "at"}`, as in `status`
  below. A `working` status written over a `done` one keeps that one's
  `after_answers` as `answers_done`.
  A review with notes files holds the status in each of them instead, and a
  status there outranks this file.

- `<id>.notes.<i>.json`, the notes of the listed document at position `<i>`,
  written whole by the page's surface and by `compass review --reply`,
  `--progress`, `--tour` and `--propose-move`:
  `{"id", "index", "file", "notes", "draft", "status", "tour"}`.
  `notes` is a list of `{"id", "kind", "anchor", "resolved", "deleted",
  "messages"}`, `anchor` being `{"card_id", "card", "quote"}` (the card's id,
  its title and the quoted words) and `messages` a list of `{"author", "at",
  "text"}`, `author` being `"human"` or `"compass"` and `at` an ISO time. A
  note that Compass proposed to move also carries `proposal`, `{"card_id",
  "at"}`; the anchor changes only when the human accepts the move on the page.
  A page writes into the anchor of each placed note `slide_id` and `spot`,
  `{"y", "x"}`, the top left of the mark on its slide as fractions of the box
  around the slide's cards; `notes_in_page_order` orders notes by them.
  A note from which the human deleted messages carries `removed`, a list of
  `{"author", "at"}`, one per deleted message: a message it names is left out
  of the note's `messages` whenever the page's notes are merged in. A note with
  no messages left is not open, as a note just drawn. A verdict note (kind
  `good`, `bad` or `research` on a whole card) carries `confidence`, `"sure"`,
  `"maybe"`, `"guess"` or null, and `confidence_at`, the ISO time it was last
  set or cleared; a confidence changed after the note's last message makes the
  note open. A verdict note written with no `confidence` field holds its
  confidence as human messages of those words, the latest one counting.
  `draft` is the text the human has typed and not yet sent, and `draft_note`
  the id of the note that draft replies to, absent for a draft of a new
  note; `drafts` maps each note id to the text typed in that note and not
  yet sent, so a page that loads again gives every note its words back, and
  `draft` and `draft_note` name the one typed last. `drafts_by` maps the id of a
  note to the name of the page load that wrote its draft, when that page has one,
  and is absent when it holds nothing.
  `status` is null or `{"state": "working"|"done", "text", "step",
  "of", "after_send", "after_answers", "at"}`, `at` the ISO time it was written, `step` and `of` being integers or null,
  `after_send` the number of the newest send taken when the status was
  written and `after_answers` the number of answer and revision files handed on
  (their `.taken` markers exist) when it was written. `tour` is the list of this document's `{"note"?, "card"?, "text"}`
  steps, each naming a note, a card of the document's page, or both, and
  holding one or two sentences; `tour_plan` lists, for each step of the whole
  review's tour in order, the position of the document that holds it, so a
  page knows which of its steps comes where and which document the step
  before or after it is on; `tour_stored` true once
  `compass review --tour` stored the tour of this review (a tour seeded from an
  earlier review leaves it absent), and `tour_seen` the highest tour round
  the human has seen, with `tour_seen_page` the hash of the page file the
  tour of that round was shown on. A note is open when it is
  neither resolved nor deleted and its last message is the human's.
  Two pages of one document number their notes alike, so `page_ids` maps the
  name of a page load to `{page id: file id}` for each note made on it, and ""
  to that of the notes stored under another id for the pages that give no name.
  It is written with the notes and holds the `PAGES_KEPT` pages that gained an
  id last, and every other one with a note that holds no message.
  Every write is whole: a temporary file, then a rename. A file that is not
  yet whole JSON reads as absent. Writers of one file take turns through
  `<id>.notes.<i>.json.lock`. Messages merge as a union keyed by author and
  time and are kept in time order; no message is ever removed. A host that
  serves a page writes through `save_page_notes`, `save_draft`,
  `mark_tour_seen` and `accept_move`, which create the file on the page's
  first write, and through `write_send`, which takes its number under
  `<id>.send.lock`. A message from
  Compass never sets `resolved` or `deleted`, and a note marked deleted stays
  in the file and is never handed on as open.

- `serve.json`, beside the requests: `{"port", "pid", "secret"}`, written by
  the note service when it binds its port (`reviewserve`). The secret is made
  once per project and kept across restarts; a review's page address carries
  `HMAC-SHA256(secret, review id)` as its token. `serve.lock` is held for the
  moment a start decides whether a service already runs and binds a port.
  Neither names a review, and no request, verdict or notes file depends on
  them.

- `<id>.send.<n>.json`, written by the surface when the human sends his
  notes on one document: `{"id", "n", "index", "file", "at"}`, `<n>` counting
  the review's sends from 1 and `index` the document's position. A send does
  not answer the review. `<id>.send.<n>.taken`, the empty marker a waiter
  writes beside a send once it has handed it on, so a later `compass review
  --wait <id>` takes up the next one. Nothing removes a send or its marker.

- Answers: the notes file of a page also holds `answers`, `{<id>: {"choice",
  "text", "about", "at"}}`, the human's answer to each question card and each
  marked guess of the page. `<id>` is the card id for a question and
  `<card-id>.g<k>` for the `k`-th marked guess of a card; `choice` is one word or
  null, `text` a string, `about` the words of the question or guess answered and
  `at` an ISO time. The page's surface writes an answer whole each time, through
  `save_answer`; a write of notes, a draft or a send leaves `answers` as it is.
  Every question also offers the choice `other`, whether or not the page's
  radios list it; its text holds the explanation, and without one the question
  is open.
- Widgets: the notes file of a page also holds `widgets`, `{"[<type>, <id>]":
  {"record", "at"}}` (the key a JSON list of the type and the id), the whole record each widget of the page last saved, written
  through `save_widget` and read with `held_widgets`. A widget record whose id is
  an answer of the page is also written as that answer, so `answers` stays the
  source of the sends.
  `sent_answers`, `{<id>: {"choice", "text"}}`, holds what the sends handed on
  printed, and is written only by the waiter that prints a send.

  A send hands on, after its `sent` line and its `note` lines, one block of
  answers. Its first line is `answers <review-id> send <n>: <K> changed of <M>`:
  `M` the answers the notes file holds, `K` those whose choice or text differs
  from `sent_answers` (all of them at the first send). One line follows for each
  changed answer, in page order (slide, then card, the question's own answer
  before its guesses): `<id> <choice> <text>`, `choice` one word or `-` when none
  is chosen, `text` the answer's text as a JSON string, so a line break or a quote
  in it never splits or ends the line. A send with no changed answer prints no
  block. A verdict prints the block with every answer held, its first line
  `answers <review-id> verdict: <M> of <M>`. Page order is that of the
  `data-answer-id` fieldsets of the page document.

A subagent may edit a review's documents from the moment a send is taken until
a notes file of the review carries `status.state` `"done"`: that is a send
round (`send_round_open`).

A read-only request (`"read_only": true`) holds a page the human reads and
nothing to answer. It counts as answered from the moment it is written: no
document of it waits on the human, `pending` and `list_waiting_reviews` leave
it out, `answer_document` and `finish` refuse it with reason `read_only`, and
`review_state` allows no action and marks the state `"read_only": true`. It
stays open like a revisable review and closes when `<id>.closed` is written
(`close`), when a later request lists one of its documents, or `REVISE_SECONDS`
after its request file was written.

A request not yet answered is pending; while it is pending every file it
lists that the human has not answered belongs to the human, except in a send
round. Removing a pending request's file withdraws it: its
waiter ends and the surface drops the review. The surfaces themselves live
in `review_surfaces`.
"""

import contextlib
import copy
import glob
import html
import json
import math
import os
import posixpath
import re
import secrets
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import proctree
import review_surfaces

REVIEW_DIR = ("tmp", "review")
VERDICTS = ("approved", "changes")
CARRIED_LISTS = ("comments", "edited")
SHORT_SHA = 10
MAX_DIFF_LINES = 2000
ORPHAN_SECONDS = 3600
REVISE_SECONDS = 24 * 3600
STAMP = 15
EDITOR_SETTING = "review_editor"
PREFERENCE_SETTING = "review_prefers"
PREFERENCE_MARKDOWN = "markdown"
MARKDOWN_EDITOR_SETTING = "markdown_editor"
PER_USER_EDITORS = ("vscode", "cursor")
YAML_NULLS = ("null", "Null", "NULL", "~")
_SETTING_LINE = re.compile(rf"^{EDITOR_SETTING}[ \t]*:[ \t]*(.*)$")
_PREFERENCE_LINE = re.compile(rf"^{PREFERENCE_SETTING}[ \t]*:")
_MARKDOWN_EDITOR_LINE = re.compile(rf"^{MARKDOWN_EDITOR_SETTING}[ \t]*:")
_SHA = re.compile(r"[0-9a-fA-F]{7,64}")
PROGRESS_STATES = ("working", "done")
# How long a claim that Compass is on a review stands with nothing to back it: a take that
# no turn has followed, or a `working` status of a review whose session keeps no turn record.
STALL_SECONDS = 600
# How long a turn reads as running with no hook event of its session: longer than the
# longest foreground command.
TURN_QUIET_SECONDS = 900
# How often a status is judged again while only the passing of time or the end of a process
# can change it with no file changing.
RECHECK_SECONDS = 30
# How long a session that was just woken reads as running before its first hook event.
WAKE_GRACE_SECONDS = 120
# The Stop hooks of one turn run side by side: a wake recorded this short a time ago is of
# the same turn end.
SAME_STOP_SECONDS = 5
LAST_WORDS_CHARS = 240
TOUR_STEP_SENTENCES = 2
LOCK_SECONDS = 30
RENAME_TRIES = 50
# The folder of the sessions that own a review, beside the review folder.
OWNERS_NAME = "owners"
READ_TRIES = 50
# How many page loads `page_ids` of a notes file holds.
PAGES_KEPT = 64
_NOTES_NAME = re.compile(r"\.notes\.(\d+)\.json$")
_SEND_NAME = re.compile(r"\.send\.(\d+)\.json$")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_PARTIAL_NAME = re.compile(r"\.verdict\.(\d+)\.json$")
_FIELDSET_TAG = re.compile(r"<fieldset\b[^>]*>", re.I)
_CARD_ID = re.compile(r"""<[a-zA-Z][^>]*?\sdata-card-id\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_ANSWER_ID = re.compile(r'\bdata-answer-id="([^"]*)"')
_ANSWER_ABOUT = re.compile(r'\bdata-about="([^"]*)"')
_INPUT_TAG = re.compile(r"<input\b[^>]*>", re.I)
_INPUT_TYPE = re.compile(r'\btype="radio"', re.I)
_INPUT_VALUE = re.compile(r'\bvalue="([^"]*)"')
OTHER_CHOICE = "other"
_GUESS_ANSWER = re.compile(r"^(.*)\.g(\d+)$", re.S)
_REVISION_NAME = re.compile(r"\.revision\.(\d+)\.(\d+)\.json$")
_REVISION_NAME = re.compile(r"\.revision\.(\d+)\.(\d+)\.json$")


class GitUnavailable(Exception):
    """The review cannot be tied to a commit; the message is the reason."""


def _setting_value(text, name=EDITOR_SETTING):
    """The value of the setting `name` in the text of a plugin.yaml: the first
    top-level line naming it, with its quotes and trailing comment removed;
    None when absent, empty or a YAML null written without quotes."""
    pattern = re.compile(rf"^{re.escape(name)}[ \t]*:[ \t]*(.*)$")
    for line in text.splitlines():
        found = pattern.match(line)
        if not found:
            continue
        value = found.group(1).strip()
        if value[:1] in ("'", '"'):
            end = value.find(value[0], 1)
            value = value[1:end] if end > 0 else value[1:]
        else:
            value = re.split(r"(?:^|\s)#", value, maxsplit=1)[0].strip()
            if value in YAML_NULLS:
                return None
        return value.strip() or None
    return None


def _plugin_setting(compass_vault, name):
    """The setting `name` of the vault's `meta/plugin.yaml`, or None when the
    file or the setting is missing or unreadable."""
    try:
        data = (Path(compass_vault) / "meta" / "plugin.yaml").read_bytes()
    except OSError:
        return None
    return _setting_value(data.decode("utf-8-sig", errors="replace"), name)


def _lowered(value):
    """`value` lower-cased: editor names are read without regard to case."""
    return value.lower() if value else None


def review_editor(compass_vault):
    """The surface name `review_editor` gives in the vault's
    `meta/plugin.yaml`, lower-cased, or None when the file or the setting is
    missing or unreadable."""
    return _lowered(_plugin_setting(compass_vault, EDITOR_SETTING))


def prefers_markdown(compass_vault):
    """True when the vault's `meta/plugin.yaml` holds the top-level line
    `review_prefers: markdown`: the project's human asked for a Markdown
    editor, as `compass review --editor` records for a Markdown editor. The
    value is read in any letter case."""
    return _lowered(_plugin_setting(compass_vault, PREFERENCE_SETTING)) == PREFERENCE_MARKDOWN


def markdown_editor(compass_vault):
    """The program `markdown_editor` names in the vault's `meta/plugin.yaml`
    for opening a record from a browser review, lower-cased, or None when the
    file or the setting is missing or unreadable."""
    return _lowered(_plugin_setting(compass_vault, MARKDOWN_EDITOR_SETTING))


def _vault_of(document):
    """The `.compass` directory holding `document`, or None when it sits in
    none."""
    try:
        parents = Path(document).resolve().parents
    except OSError:
        return None
    return next((parent for parent in parents if parent.name == ".compass"), None)


def _installable(surface, compass_vault):
    """True when the surface says it can be set up for the vault, which a
    review then does on first use. A surface that gives no such answer
    cannot."""
    check = getattr(surface, "installable", None)
    return bool(check and check(compass_vault))


def pending_step(surface, compass_vault):
    """The one step only the human can take before `surface` shows reviews
    for the vault, or None when it has none."""
    step = getattr(surface, "pending_step", None)
    return step(compass_vault) if step else None


def _lacks_browser(named):
    """True when `named` is the browser surface and this machine has no
    browser, so reviews go where a setting-less project's reviews go."""
    return named == review_surfaces.web.NAME and not review_surfaces.web.find_browser()


def _order_browser_last():
    """Every registered surface with the browser last: the Markdown editors in
    their registered order, then `web`."""
    return sorted(review_surfaces.SURFACES, key=lambda s: s.NAME == review_surfaces.web.NAME)


def _pick_resolvers(surface):
    """The surfaces a request is resolved against: its own surface, else every
    registered one with the browser last."""
    return [surface] if surface else _order_browser_last()


def _markdown_surfaces():
    """The registered surfaces other than the browser, in registered order."""
    return [s for s in review_surfaces.SURFACES if s.NAME != review_surfaces.web.NAME]


def _first_ready(surfaces, probe):
    """The first of `surfaces` that can show `probe` as things stand,
    installing nothing, or None."""
    with review_surfaces.check_only():
        return next((s for s in surfaces if s.configuration(probe)[0] is not None), None)


def selected_surface(compass_vault, probe=None):
    """The surface reviews of the vault go to, by one rule for delivery, the
    automatic install and the doctor report. With `review_prefers: markdown`
    in plugin.yaml it is a Markdown editor: the one `review_editor` names,
    else the first one that is ready, else the first one that can be
    installed, else the browser when the machine has one. Without that line it is the browser whenever the machine has
    one and the document sits below a `.compass` folder, whatever
    `review_editor` says; on a machine with no browser it is the Markdown
    editor `review_editor` names, else the first one that is ready, else the
    first one that can be installed. None when `review_editor` names no
    registered surface or nothing qualifies. `probe` is the document a
    surface is asked about; it defaults to the vault's `index.md`."""
    named = review_editor(compass_vault)
    chosen = review_surfaces.named(named) if named else None
    if named and chosen is None:
        return None
    web = review_surfaces.web
    probe = probe or Path(compass_vault) / "index.md"
    markdown = _markdown_surfaces()
    if prefers_markdown(compass_vault):
        if chosen is not None and chosen.NAME != web.NAME:
            return chosen
        ready = _first_ready(markdown, probe)
    else:
        if chosen is not None and chosen.NAME == web.NAME and web.find_browser():
            return chosen
        ready = _first_ready([web] + markdown, probe)
        if ready is web:
            return web
        if chosen is not None and chosen.NAME != web.NAME:
            return chosen
    if ready is not None:
        return ready
    installable = next((s for s in markdown if _installable(s, compass_vault)), None)
    if installable is None and prefers_markdown(compass_vault) and web.find_browser():
        return web
    return installable


def shows_in_browser(surface):
    """True when `surface` is the browser surface."""
    return surface.NAME == review_surfaces.web.NAME


def known_editors():
    """The registered surface names, comma separated."""
    return ", ".join(s.NAME for s in review_surfaces.SURFACES) or "none"


def choose(document):
    """`(surface, context, None)` for the surface that shows `document`, else
    `(None, None, reason)`. The surface is `selected_surface` of the
    document's own vault, and the reason names what stops it, with the step
    the human takes when there is one. A document in no vault, or a vault
    where no surface is ready or installable, is offered to every surface in
    turn and the reasons are joined; the browser takes only a document inside
    a `.compass` vault, so any other goes to the first Markdown editor that
    shows it."""
    vault = _vault_of(document)
    if vault is not None:
        named = review_editor(vault)
        if named and review_surfaces.named(named) is None:
            return None, None, f"{EDITOR_SETTING} names {named}, which is not a review editor (known: {known_editors()})"
        surface = selected_surface(vault, document)
        if surface is not None:
            context, reason = surface.configuration(document)
            if context is not None:
                return surface, context, None
            step = pending_step(surface, vault)
            lead = f"{EDITOR_SETTING} names {surface.NAME}: " if named == surface.NAME else ""
            return None, None, lead + reason + (f"; {step}" if step else "")
    reasons = []
    for surface in _order_browser_last():
        context, reason = surface.configuration(document)
        if context is not None:
            return surface, context, None
        reasons.append(reason)
    return None, None, "; ".join(reasons) or "no review surface is registered"


def editor_report(compass_vault):
    """`(status, detail, fix)` saying which editor reviews open in, status
    `OK`, `WARN` or `FAIL`, from the same `selected_surface` delivery uses.
    No editor set up is `OK`, since reviews then go through the terminal. A
    selected editor that cannot show reviews yet is a `WARN` when the setting
    names it or a step only the human can take is waiting; one that the first
    review will install is `OK` when nothing names it. A `review_editor`
    naming no registered surface is a `FAIL`. A `review_editor` naming the
    browser on a machine with no browser reads as no setting. When no
    setting and no `review_prefers: markdown` line names the editor and the
    machine has no browser, the detail says so; with no Markdown editor to take the reviews either, a `review_editor`
    naming the browser is a `WARN`."""
    named = review_editor(compass_vault)
    where = f"set {EDITOR_SETTING} in .compass/meta/plugin.yaml"
    if named and review_surfaces.named(named) is None:
        known = known_editors()
        return ("FAIL", f"{EDITOR_SETTING} names {named}, which is not a review editor (known: {known})",
                f"{where} to one of: {known}")
    browserless = _lacks_browser(named)
    chosen = selected_surface(compass_vault)
    if chosen is None:
        if browserless:
            return ("WARN", f"{EDITOR_SETTING} names {review_surfaces.web.NAME}, but this machine has no browser "
                    "and no Markdown editor is set up; reviews are asked in the terminal",
                    f"install a browser, or {where}")
        return "OK", "no review editor is set up; reviews are asked in the terminal", None
    named = named if chosen.NAME == named and not browserless else None
    reason = ""
    if not named and not prefers_markdown(compass_vault) and not review_surfaces.web.find_browser():
        reason = ", because this machine has no browser"
    with review_surfaces.check_only():
        ready = chosen.configuration(Path(compass_vault) / "index.md")[0] is not None
    if ready:
        if named:
            return "OK", f"reviews open in {named} ({EDITOR_SETTING} in plugin.yaml)", None
        return "OK", f"reviews open in {chosen.NAME}{reason}", None
    source = f" ({EDITOR_SETTING} in plugin.yaml)" if named else ""
    step = pending_step(chosen, compass_vault)
    if step:
        return "WARN", f"reviews are meant to open in {chosen.NAME}{source}{reason}, which is not set up yet", step
    if _installable(chosen, compass_vault):
        if named:
            return ("WARN", f"{EDITOR_SETTING} names {chosen.NAME}; its add-on is not installed yet and the first "
                    "review installs it", "run compass review --install to install it now")
        return "OK", f"reviews open in {chosen.NAME}{reason}; its add-on installs on the first review", None
    return ("WARN", f"{EDITOR_SETTING} names {chosen.NAME}, which is not set up; reviews are asked in the terminal",
            f"run compass review --install, or {where}")


def _with_setting(text, name):
    """`text` of a plugin.yaml with the first top-level `review_editor` line
    set to `name`, every other line kept as it is; the line is appended when
    the text has none. A replaced line keeps its line ending and a leading
    byte-order mark. A Markdown editor also gets the line `review_prefers:
    markdown`, which stays beside the editor line when it exists and is
    otherwise added right after it, never twice; `web` removes every
    top-level `review_prefers` line."""
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    lines = re.findall(r"[^\n]*\n|[^\n]+", text[len(bom):])
    newline = "\r\n" if "\r\n" in text else "\n"
    at = next((i for i, line in enumerate(lines) if _SETTING_LINE.match(line.rstrip("\r\n"))), None)
    if at is None:
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += newline
        lines.append(f"{EDITOR_SETTING}: {name}{newline}")
        at = len(lines) - 1
    else:
        bare = lines[at].rstrip("\r\n")
        lines[at] = f"{EDITOR_SETTING}: {name}{lines[at][len(bare):]}"
    marked = [i for i, line in enumerate(lines) if _PREFERENCE_LINE.match(line.rstrip("\r\n"))]
    if name == review_surfaces.web.NAME:
        lines = [line for i, line in enumerate(lines) if i not in marked]
    else:
        preference = f"{PREFERENCE_SETTING}: {PREFERENCE_MARKDOWN}"
        if marked:
            first = marked[0]
            bare = lines[first].rstrip("\r\n")
            lines[first] = preference + lines[first][len(bare):]
            lines = [line for i, line in enumerate(lines) if i == first or i not in marked]
        else:
            ending = lines[at][len(lines[at].rstrip("\r\n")):]
            if not ending:
                lines[at] += newline
                ending = newline
            lines.insert(at + 1, preference + ending)
    return bom + "".join(lines)


def _replace_file(path, data):
    """Write `data` to `path` whole: a temporary file in the same folder
    moved over it, and removed when the move does not happen."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(data)
        _when_released(lambda: os.replace(tmp, path))
    finally:
        tmp.unlink(missing_ok=True)


def to_web(compass_vault):
    """Move a project that names a Markdown editor and holds no preference for
    one to the browser. When `review_editor` in the vault's `meta/plugin.yaml`
    names a registered Markdown editor and the file holds no
    `review_prefers: markdown` line, the line becomes `review_editor: web` and
    a `markdown_editor` line naming the old editor is written beside it unless
    the file already has one, so Open on a review page opens the editor the
    project had. Every other line, line ending, byte-order mark and the last
    line's missing newline stay as they are. Returns the one line saying so;
    None when the file is missing, names the browser, another name or none,
    holds the preference, or was moved before."""
    path = Path(compass_vault) / "meta" / "plugin.yaml"
    try:
        text = path.read_bytes().decode("utf-8", errors="surrogateescape")
    except OSError:
        return None
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    body = text[len(bom):]
    if _setting_value(body, PREFERENCE_SETTING) == PREFERENCE_MARKDOWN:
        return None
    lines = re.findall(r"[^\n]*\n|[^\n]+", body)
    at = next((i for i, line in enumerate(lines) if _SETTING_LINE.match(line.rstrip("\r\n"))), None)
    if at is None:
        return None
    old = _lowered(_setting_value(lines[at].rstrip("\r\n"))) or ""
    editor = review_surfaces.named(old)
    if editor is None or editor.NAME == review_surfaces.web.NAME:
        return None
    newline = "\r\n" if "\r\n" in body else "\n"
    ending = lines[at][len(lines[at].rstrip("\r\n")):]
    lines[at] = f"{EDITOR_SETTING}: {review_surfaces.web.NAME}{ending}"
    held = next((i for i, line in enumerate(lines) if _MARKDOWN_EDITOR_LINE.match(line.rstrip("\r\n"))), None)
    if held is None:
        lines[at] = lines[at] if ending else lines[at] + newline
        lines.insert(at + 1, f"{MARKDOWN_EDITOR_SETTING}: {old}{ending}")
    elif _setting_value(lines[held].rstrip("\r\n"), MARKDOWN_EDITOR_SETTING) is None:
        held_ending = lines[held][len(lines[held].rstrip("\r\n")):]
        lines[held] = f"{MARKDOWN_EDITOR_SETTING}: {old}{held_ending}"
    data = (bom + "".join(lines)).encode("utf-8", errors="surrogateescape")
    try:
        _replace_file(path, data)
    except OSError as exc:
        return f"reviews could not be moved to your browser: {exc}"
    return (f"reviews now open in your browser; the Markdown opens in {old} from the page; "
            f"to review in {old} instead, run compass review --editor {old}")


def set_editor(compass_vault, name):
    """Make `name` the vault's review editor: write the `review_editor` line
    in `meta/plugin.yaml` (with the `review_prefers: markdown` line for a
    Markdown editor, without it for `web`) and let the surface prepare itself
    for the project.
    Returns `(lines, step)`: what was done, one line each, and the step only
    the human can take before reviews open there, or None. A line starting
    `<name>: failed` or `<name>: skipped` says the surface could not be
    prepared. Raises ValueError for a name no registered surface has and
    OSError when plugin.yaml cannot be written."""
    name = (name or "").strip().lower()
    surface = review_surfaces.named(name)
    if surface is None:
        raise ValueError(f"{name or 'an empty name'} is not a review editor (known: {known_editors()})")
    path = Path(compass_vault) / "meta" / "plugin.yaml"
    try:
        text = path.read_bytes().decode("utf-8", errors="surrogateescape")
    except FileNotFoundError:
        text = ""
    path.parent.mkdir(parents=True, exist_ok=True)
    _replace_file(path, _with_setting(text, name).encode("utf-8", errors="surrogateescape"))
    lines = [f"{EDITOR_SETTING} set to {name} in {path}"]
    prepare = getattr(surface, "prepare", None)
    if prepare:
        try:
            lines.append(f"{name}: {prepare(compass_vault)}")
        except OSError as exc:
            lines.append(f"{name}: failed: {exc}")
    return lines, pending_step(surface, compass_vault)


def shared_checks():
    """A `with` block inside which the surfaces keep what they learn from their
    editors, so checking several documents asks each editor once."""
    return review_surfaces.shared_listings()


def review_dir(compass_vault):
    return Path(compass_vault).joinpath(*REVIEW_DIR)


def vault_of_request(request_path):
    """The `.compass` vault holding the request file `request_path`: the
    inverse of `review_dir`."""
    return Path(request_path).parents[len(REVIEW_DIR)]


def new_id():
    return time.strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(3)


def _relative(document, root):
    return Path(document).resolve().relative_to(Path(root).resolve()).as_posix()


def changes_path(request_path):
    """The `<id>.changes.diff` file beside a request file."""
    name = Path(request_path).name.replace(".request.json", ".changes.diff")
    return Path(request_path).with_name(name)


def closed_path(request_path):
    """The `<id>.closed` marker beside a request file."""
    name = Path(request_path).name.replace(".request.json", ".closed")
    return Path(request_path).with_name(name)


def close(compass_vault, request_id):
    """Close the review whose id is exactly `request_id` by writing its
    `<id>.closed`. Returns None when no such request exists, else the list of
    its documents still waiting on the human: empty when the review closed;
    otherwise the review stays open. Nothing is removed. `FileUnreadable` when
    an answer file stays held."""
    found = find_request(compass_vault, request_id)
    if found is None:
        return None
    path, request = found
    names = request_files(request)
    with deciding():
        waiting = [names[i] for i in sorted(waiting_indexes(path, request))]
    if not waiting:
        closed_path(path).write_bytes(b"")
    return waiting


def move_out(compass_vault, request, target):
    """For a several-document `request` that lists `target` unanswered, write
    `<id>.moved.<i>` for it, so a newer review answers that document while the
    request's other documents stay open. True when a marker was written."""
    if request is None or len(request_files(request)) < 2:
        return False
    found = find_request(compass_vault, request.get("id"))
    if found is None:
        return False
    path = found[0]
    target = Path(target).resolve()
    surface = review_surfaces.named(request.get("surface"))
    names = request_files(request)
    for i in sorted(waiting_indexes(path, request)):
        for candidate in _pick_resolvers(surface):
            listed = candidate.resolve({**request, "file": names[i]}, compass_vault)
            if listed is not None and _same_path(Path(listed).resolve(), target):
                moved_path(path, i).write_bytes(b"")
                return True
    return False


def seen_path(request_path):
    """The `<id>.seen` file beside a request file."""
    name = Path(request_path).name.replace(".request.json", ".seen")
    return Path(request_path).with_name(name)


def _drop_orphan_claims(directory):
    """Remove every `<id>.seen` in `directory` older than `ORPHAN_SECONDS`
    whose `<id>.request.json` is gone: a claim written after its request was
    withdrawn. A newer one stays, since its request may still be on its way."""
    now = time.time()
    for claim in Path(directory).glob("*.seen"):
        request = claim.with_name(claim.name[: -len(".seen")] + ".request.json")
        try:
            if not request.exists() and now - claim.stat().st_mtime > ORPHAN_SECONDS:
                claim.unlink(missing_ok=True)
        except OSError:
            continue


def _when_released(action):
    """`action()`, tried again while another process holds its file open:
    Windows refuses to delete or rename over a file the service is reading."""
    for attempt in range(RENAME_TRIES):
        try:
            return action()
        except PermissionError:
            if attempt == RENAME_TRIES - 1:
                raise
            time.sleep(0.02)


def _write_atomic(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    _when_released(lambda: os.replace(tmp, path))


def _listed_paths(request, compass_vault):
    """The resolved path of each document a request lists, by position; None
    for a document no surface can place."""
    surface = review_surfaces.named(request.get("surface"))
    found = []
    for name in request_files(request):
        placed = None
        for candidate in _pick_resolvers(surface):
            listed = candidate.resolve({**request, "file": name}, compass_vault)
            if listed is not None:
                placed = _resolve(listed)
                break
        found.append(placed)
    return found


def _earlier_bodies(compass_vault, paths, before=None):
    """`[(review id, notes body or None)]`, one per path of `paths`, from the
    newest earlier review that lists that document; `(None, None)` when no
    earlier review lists it. `before` is a request id: only requests stamped
    before it count; with None every request in the folder counts. The files
    read are left as they are."""
    directory = review_dir(compass_vault)
    wanted = [Path(p).resolve() for p in paths]
    found = [(None, None)] * len(wanted)
    if not directory.is_dir():
        return found
    limit = before[:STAMP] if before else None
    unplaced = set(range(len(wanted)))
    for path in sorted(directory.glob("*.request.json"), reverse=True):
        if not unplaced:
            break
        if limit is not None and path.name[:STAMP] >= limit:
            continue
        earlier = read_json(path)
        if earlier is None or not isinstance(earlier.get("id"), str) or is_read_only(earlier):
            continue
        for position, placed in enumerate(_listed_paths(earlier, compass_vault)):
            slot = next((i for i in sorted(unplaced) if placed is not None and _same_path(placed, wanted[i])), None)
            if slot is None:
                continue
            unplaced.discard(slot)
            found[slot] = (earlier["id"], _read_present(notes_path(path, position)))
    return found


def _kept_notes(body):
    """The notes of a notes body that are not deleted."""
    return [n for n in (body["notes"] if body else [])
            if isinstance(n, dict) and isinstance(n.get("id"), str) and n.get("deleted") is not True]


def carried_notes(compass_vault, paths, before=None):
    """`[(review id, notes, tour)]`, one per path of `paths`, from the newest
    earlier review that lists that document: its notes that are not deleted,
    each with all its messages, kind, resolved flag and anchor, plus
    `carried_from` naming that review, and its tour steps that name a kept
    note or name a card and no note. A document no earlier review lists gets `(None, [], [])`; one an
    earlier review lists with no notes gets that review's id and no notes.
    `before` is a request id: only requests stamped before it count; with None
    every request in the folder counts. The files read are left as they are."""
    found = []
    for rid, body in _earlier_bodies(compass_vault, paths, before):
        kept = _kept_notes(body)
        ids = {n["id"] for n in kept}
        tour = body.get("tour") if body else None
        steps = [_tour_step(t) for t in (tour if isinstance(tour, list) else [])
                 if isinstance(t, dict) and isinstance(t.get("text"), str)
                 and (t.get("note") in ids if "note" in t else isinstance(t.get("card"), str))]
        found.append((rid, [{**copy.deepcopy(n), "carried_from": rid} for n in kept], steps))
    return found


def is_revision(request_path):
    """Whether the request at `request_path` was written for a document an
    earlier review listed (its `"revision": true`)."""
    request = read_json(request_path)
    return request is not None and request.get("revision") is True


def _unique_note_ids(notes):
    """`notes` with each repeated id replaced by a fresh one."""
    taken = {n["id"] for n in notes}
    seen = set()
    out = []
    for note in notes:
        if note["id"] in seen:
            fresh = _fresh_note_id(taken)
            taken.add(fresh)
            note = {**note, "id": fresh}
        seen.add(note["id"])
        out.append(note)
    return out


def write_request(compass_vault, surface, root, document, title=None, step_aside=True, commit=None,
                  documents=None, session="", project="", changes=b"", revisable=False, carried=None,
                  read_only=False):
    """Write a request for `document` on `surface` (its `NAME`), `file`
    relative to `root`, recording the git `commit` it was sent at; return
    `(request, request_path)`. `documents`, a list of `(path, why)` starting
    with `document`, makes it a request for several files that also carries
    `files`, `session` and `project`. A request for a document an earlier
    review listed also carries `"revision": true`. Non-empty `changes` (bytes, see
    `changes_record`) is saved beside the request, ahead of it. `revisable`
    writes `"revisable": true`, keeping the review open after every document
    is answered. Each document an earlier review listed starts with that
    review's notes and tour for it (`carried_notes`); the notes files are
    written whole before the request file, so no page sees the review without
    them.
    `carried`, a `carried_notes` result taken before an older review was
    withdrawn, is used in place of a fresh lookup. `read_only` writes `"read_only":
    true` in place of `revisable`: a page to read carries no notes of an earlier
    review and no `revision` mark."""
    rid = new_id()
    request = {"id": rid, "surface": surface, "file": _relative(document, root)}
    if documents:
        request["files"] = [{"file": _relative(path, root), "why": why or None} for path, why in documents]
        request["session"] = session or ""
        request["project"] = project or ""
    request.update({"title": title, "return": bool(step_aside), "commit": commit})
    if read_only:
        request["read_only"] = True
    elif revisable:
        request["revisable"] = True
    directory = review_dir(compass_vault)
    directory.mkdir(parents=True, exist_ok=True)
    _drop_orphan_claims(directory)
    path = directory / f"{rid}.request.json"
    record = changes_path(path)
    listed = request_files(request)
    if read_only:
        carried = []
    elif carried is None:
        carried = carried_notes(compass_vault, [p for p, _ in documents] if documents else [document], before=rid)
    if any(earlier is not None for earlier, _, _ in carried[:len(listed)]):
        request["revision"] = True
    seeded = []
    try:
        for position, (_, notes, tour) in enumerate(carried[:len(listed)]):
            if notes:
                target = notes_path(path, position)
                _write_new(target, {"id": rid, "index": position, "file": listed[position],
                                    "notes": _unique_note_ids(notes), "draft": "", "status": None,
                                    "tour": copy.deepcopy(tour)})
                seeded.append(target)
        if changes:
            _write_atomic(record, changes)
        _write_atomic(path, json.dumps(request, indent=2).encode("utf-8"))
    except OSError:
        for leftover in [record, *seeded]:
            leftover.unlink(missing_ok=True)
        raise
    return request, path


def _git(root, *args):
    """The completed `git` run (bytes output) with `root` as the working
    directory; raises `GitUnavailable` when git cannot be started."""
    try:
        return subprocess.run(["git", *args], cwd=root, capture_output=True)
    except OSError as exc:
        raise GitUnavailable(f"git cannot be run ({exc})")


def _git_together(root, *commands):
    """`_git(root, *command)` of each of `commands`, all running side by side."""
    running = []
    try:
        for command in commands:
            running.append(subprocess.Popen(["git", *command], cwd=root, stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE))
    except OSError as exc:
        for process in running:
            process.kill()
            process.communicate()
        raise GitUnavailable(f"git cannot be run ({exc})")
    done = []
    for process in running:
        out, err = process.communicate()
        done.append(subprocess.CompletedProcess(process.args, process.returncode, out, err))
    return done


def _text(data):
    return data.decode("utf-8", errors="replace")


_ONCE = threading.local()


@contextlib.contextmanager
def resolved_once():
    """A `with` block inside which this thread resolves each path, and asks git
    for each folder's repository, once: for a command, during which no file
    moves."""
    held = getattr(_ONCE, "held", None)
    _ONCE.held = ({}, {}) if held is None else held
    try:
        yield
    finally:
        _ONCE.held = held


def forget_resolved():
    """Drop what `resolved_once` holds, keeping the block open."""
    held = getattr(_ONCE, "held", None)
    if held is not None:
        for table in held:
            table.clear()


def _resolve(path):
    """`Path(path).resolve()`."""
    held = getattr(_ONCE, "held", None)
    if held is None:
        return Path(path).resolve()
    key = str(path)
    found = held[0].get(key)
    if found is None:
        found = held[0][key] = Path(path).resolve()
    return found


def repo_of(document, label=None):
    """`(root, relative_path)` of `document` inside its git repository: the
    repository's top directory and the document's path from it, forward
    slashes. Raises `GitUnavailable` outside a repository or without git;
    `label` is how its message names the document."""
    document = Path(document)
    held = getattr(_ONCE, "held", None)
    result = None if held is None else held[1].get(str(document.parent))
    if result is None:
        try:
            result = subprocess.run(
                ["git", "-C", str(document.parent), "rev-parse", "--show-toplevel", "--show-prefix"],
                capture_output=True)
        except OSError as exc:
            raise GitUnavailable(f"git cannot be run ({exc})")
        if held is not None:
            held[1][str(document.parent)] = result
    if result.returncode != 0:
        raise GitUnavailable(f"{label or document} is not in a git repository")
    lines = _text(result.stdout).splitlines()
    if not lines:
        raise GitUnavailable(f"{label or document} is not in a git repository")
    prefix = lines[1] if len(lines) > 1 else ""
    return lines[0], prefix + document.name


def committed_head(root, rel, label=None):
    """The full sha of HEAD for `rel` (a path from `root`) when it is tracked
    and equals its committed content in both the index and the worktree, or
    when git ignores it: an ignored path has no commit of its own, so it is
    reviewed as it is and the sha is only the baseline the review report
    diffs against. Raises `GitUnavailable` naming the problem otherwise,
    `label` being how it names the document."""
    status = _git(root, "--literal-pathspecs", "status", "--porcelain=v2", "--branch", "-z",
                  "--ignored", "--untracked-files=all", "--", rel)
    if status.returncode != 0:
        raise GitUnavailable(f"git status failed: {_text(status.stderr).strip()}")
    # Header lines start "# " and an ignored path "! "; any other line is a change.
    sha = ""
    for entry in _text(status.stdout).split("\0"):
        if entry.startswith("# branch.oid "):
            sha = entry.rsplit(" ", 1)[1]
        elif entry and not entry.startswith(("# ", "! ")):
            raise GitUnavailable(f"{label or rel} has uncommitted changes; commit first")
    if sha in ("", "(initial)"):
        raise GitUnavailable("the repository has no commits yet; commit first")
    return sha


def _inside(root, directory):
    """`directory`'s path from `root` as git names it, with a trailing slash,
    or None when it is not an existing directory in the repository."""
    if not Path(directory).is_dir():
        return None
    result = _git(root, "-C", str(directory), "rev-parse", "--show-prefix")
    prefix = _text(result.stdout).strip()
    return prefix if result.returncode == 0 and prefix else None


def repo_paths(root, base, names):
    """The entries of `names`, paths relative to the directory `base`, as
    paths relative to the repository `root`, forward slashes, in order and
    without repeats; an absolute entry is taken as it is. An entry that is not
    a string, names a directory, or leads outside the repository is left
    out."""
    top = Path(root).resolve()
    found = []
    for name in names:
        if not isinstance(name, str) or not name:
            continue
        try:
            full = (Path(base) / name).resolve()
            rel = full.relative_to(top).as_posix()
        except (OSError, ValueError):
            continue
        if rel != "." and not full.is_dir() and rel not in found:
            found.append(rel)
    return found


def changes_since(root, commit, show=(), skip=None):
    """The lines that report what differs from `commit` in the repository:
    the `--- changes since <short sha> ---` header; `git diff <commit>` for
    the repository-relative paths in `show`, up to MAX_DIFF_LINES lines and a
    line naming the rest; `changed <path>` for every other changed path; then
    `untracked <path>` for each untracked file. Paths inside the directory
    `skip`, where the review's own request and verdict files sit, are left
    out of the `changed` and `untracked` lines. Diff lines split on newlines
    only, so a carriage return or a Unicode separator stays inside its
    line."""
    lines = [f"--- changes since {commit[:SHORT_SHA]} ---"]
    failure = None
    commands = [("-c", "core.quotepath=false", "diff", "--name-only", "--no-renames", "-z", commit),
                ("ls-files", "--others", "--exclude-standard", "-z")]
    if show:
        commands.append(("--literal-pathspecs", "-c", "color.ui=never", "diff", "--no-ext-diff", "--no-renames",
                         commit, "--", *show))
    changed, others, *diffs = _git_together(root, *commands)
    for diff in diffs:
        if diff.returncode == 0:
            body = _text(diff.stdout).split("\n")
            if body and body[-1] == "":
                body.pop()
            lines.extend(body[:MAX_DIFF_LINES])
            if len(body) > MAX_DIFF_LINES:
                lines.append(f"({len(body) - MAX_DIFF_LINES} more diff lines: git diff {commit[:SHORT_SHA]})")
        else:
            failure = f"(git diff failed: {_text(diff.stderr).strip()})"
            lines.append(failure)
    hidden = _inside(root, skip) if skip else None
    if hidden:
        # The session marks sit beside the review folder.
        hidden = (hidden, f"{hidden[:-len(Path(skip).name) - 1]}{OWNERS_NAME}/")
    shown = {os.path.normcase(path) for path in show}
    if changed.returncode == 0:
        names = [name for name in _text(changed.stdout).split("\0") if name]
        lines.extend(f"changed {name}" for name in names
                     if os.path.normcase(name) not in shown and not (hidden and name.startswith(hidden)))
    elif failure is None:
        lines.append(f"(git diff failed: {_text(changed.stderr).strip()})")
    if others.returncode == 0:
        names = [name for name in _text(others.stdout).split("\0") if name]
        lines.extend(f"untracked {name}" for name in names if not (hidden and name.startswith(hidden)))
    else:
        lines.append(f"(untracked files unavailable: {_text(others.stderr).strip()})")
    return lines


def _order(path):
    """Sort key for request files, oldest first: the timestamp in the id, then
    the time the file was written, which orders requests made in one second."""
    try:
        written = path.stat().st_mtime_ns
    except OSError:
        written = 0
    return (path.name[:15], written, path.name)


def _earlier_commits(compass_vault, documents):
    """`{index: commit}` for each of `documents` (resolved paths) that a
    request in the vault lists: the `commit` of the newest such request. A page
    to read asked nothing, so it gives no commit."""
    directory = review_dir(compass_vault)
    found = {}
    if not directory.is_dir():
        return found
    unfound = set(range(len(documents)))
    for path in sorted(directory.glob("*.request.json"), key=_order, reverse=True):
        if not unfound:
            break
        request = read_json(path)
        if (request is None or is_read_only(request) or not isinstance(request.get("commit"), str)
                or not _SHA.fullmatch(request["commit"])):
            continue
        surface = review_surfaces.named(request.get("surface"))
        for name in request_files(request):
            for candidate in _pick_resolvers(surface):
                listed = candidate.resolve({**request, "file": name}, compass_vault)
                if listed is None:
                    continue
                for i, document in enumerate(documents):
                    if i in unfound and _same_path(_resolve(listed), document):
                        found[i] = request["commit"]
                        unfound.discard(i)
    return found


def changes_record(compass_vault, root, documents):
    """The bytes of a `<id>.changes.diff`: `git diff <sha> -- <file>` run in
    the repository `root` for each of `documents` (paths, in listed order)
    that an earlier request in the vault listed, `<sha>` being the commit
    that newest request was sent at, and that differs from it. Empty when no
    listed file qualifies. A diff git cannot produce (the commit is gone)
    adds nothing."""
    resolved = [Path(document).resolve() for document in documents]
    record = b""
    for i, commit in sorted(_earlier_commits(compass_vault, resolved).items()):
        names = repo_paths(root, root, [str(resolved[i])])
        if not names:
            continue
        diff = _git(root, "--literal-pathspecs", "-c", "color.ui=never", "-c", "core.quotepath=false",
                    "diff", "--no-ext-diff", "--src-prefix=a/", "--dst-prefix=b/", "--end-of-options", commit,
                    "--", names[0])
        if diff.returncode == 0:
            record += diff.stdout
    return record


_DECIDING = threading.local()


@contextlib.contextmanager
def deciding():
    """While the block runs, this thread reads the files of a review for a
    decision: a file another process holds open is waited for, and so is a notes
    file that is not yet whole. `FileUnreadable` when one stays so."""
    held = _is_deciding()
    _DECIDING.on = True
    try:
        yield
    finally:
        _DECIDING.on = held


def _is_deciding():
    return getattr(_DECIDING, "on", False)


def read_json(path):
    """The parsed object at `path`, or None when absent or not yet a whole
    JSON object (the surface may be mid-write). Inside `deciding()` a file held
    open by another process is waited for."""
    if not _is_deciding():
        return _read_object(path)
    try:
        return read_released_json(path)
    except PermissionError as error:
        raise _held_open(path) from error


def _held_open(path):
    return FileUnreadable(f"{Path(path).name} is held open by another process")


def _read_object(path):
    """`read_json` of the file as it is at this moment."""
    try:
        return _parse_object(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _parse_object(text):
    """The JSON object `text` holds, or None."""
    try:
        value = json.loads(text or "")
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def read_released_text(path, encoding="utf-8"):
    """The text of `path`, a file another process may hold open, which Windows
    refuses to read: the read is tried again until the file is free. Raises
    `OSError`, `PermissionError` when the file stays held."""
    return _when_released(lambda: Path(path).read_text(encoding=encoding))


def read_released_json(path):
    """`read_json` of a file another process may hold open, which Windows refuses
    to read: the read is tried again until the file is free, and raises
    `PermissionError` when it stays held."""
    try:
        value = json.loads(read_released_text(path, "utf-8-sig"))
    except PermissionError:
        raise
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


_LISTING = threading.local()


@contextlib.contextmanager
def listed_by(directory, listing):
    """While the block runs, this thread's searches for a review's files in
    `directory` are answered by `listing(prefix, suffix)`, a list of names, in
    place of reading the folder."""
    held = getattr(_LISTING, "held", None)
    _LISTING.held = (Path(directory), listing)
    try:
        yield
    finally:
        _LISTING.held = held


def _make_listing(names):
    """A `listing(prefix, suffix)` for `listed_by` that answers from `names`,
    the names of one folder. A search with a prefix that holds a dot reads only
    the names sharing its first part; a search by suffix alone is kept."""
    by_stem = {}
    for name in names:
        by_stem.setdefault(name.partition(".")[0], []).append(name)
    by_suffix = {}

    def listing(prefix, suffix):
        if not prefix:
            if suffix not in by_suffix:
                by_suffix[suffix] = [name for name in names if name.endswith(suffix)]
            return by_suffix[suffix]
        stem, dot, _ = prefix.partition(".")
        return [name for name in (by_stem.get(stem, ()) if dot else names)
                if name.startswith(prefix) and name.endswith(suffix) and len(name) >= len(prefix) + len(suffix)]

    return listing


def _beside(directory, prefix, suffix):
    """The files of `directory` whose names start with `prefix` and end with
    `suffix`."""
    held = getattr(_LISTING, "held", None)
    if held is not None and held[0] == directory:
        return [directory / name for name in held[1](prefix, suffix)]
    return directory.glob(glob.escape(prefix) + "*" + suffix)


def verdict_path(request_path):
    name = Path(request_path).name.replace(".request.json", ".verdict.json")
    return Path(request_path).with_name(name)


def taken_path(request_path, index):
    """The `<id>.verdict.<index>.taken` marker beside a request file; `index`
    None names the marker of the whole `<id>.verdict.json`."""
    suffix = ".verdict.taken" if index is None else f".verdict.{index}.taken"
    name = Path(request_path).name.replace(".request.json", suffix)
    return Path(request_path).with_name(name)


def _valid_mark(entry):
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("file"), str)
        and isinstance(entry.get("read"), bool)
        and (entry.get("note") is None or isinstance(entry["note"], str))
        and ("verdict" not in entry or entry["verdict"] in VERDICTS)
    )


def valid_verdict(verdict, request):
    return (
        isinstance(verdict, dict)
        and "id" in request
        and verdict.get("id") == request["id"]
        and verdict.get("verdict") in VERDICTS
        and all(isinstance(verdict.get(key, []), list) for key in CARRIED_LISTS)
        and isinstance(verdict.get("files", []), list)
        and all(_valid_mark(entry) for entry in verdict.get("files", []))
    )


def _valid_partial(verdict, request):
    """Whether `verdict` is a well-formed answer to some documents of
    `request`: a valid verdict whose `files` entries each carry the `index` of
    a listed document, none twice."""
    entries = verdict.get("files") if isinstance(verdict, dict) else None
    if not valid_verdict(verdict, request) or not entries:
        return False
    count = len(request_files(request))
    seen = [entry.get("index") for entry in entries]
    return (all(isinstance(i, int) and not isinstance(i, bool) and 0 <= i < count for i in seen)
            and len(set(seen)) == len(seen))


def partial_verdicts(request_path, request):
    """`[(n, verdict)]` for each valid `<id>.verdict.<n>.json` beside the
    request, by `n` ascending. A file that is not yet whole JSON or is not a
    well-formed answer is left out."""
    prefix = Path(request_path).name.replace(".request.json", ".verdict.")
    found = []
    for path in _beside(Path(request_path).parent, prefix, ".json"):
        named = _PARTIAL_NAME.search(path.name)
        if not named or path.name[: -len(named.group(0))] + ".verdict." != prefix:
            continue
        verdict = read_json(path)
        if verdict is not None and _valid_partial(verdict, request):
            found.append((int(named.group(1)), verdict))
    return sorted(found, key=lambda item: item[0])


def covered_indexes(verdict):
    """The positions of the documents a `<id>.verdict.<n>.json` answers."""
    return {entry["index"] for entry in verdict["files"]}


def moved_path(request_path, index):
    """The `<id>.moved.<index>` marker beside a request file."""
    name = Path(request_path).name.replace(".request.json", f".moved.{index}")
    return Path(request_path).with_name(name)


def moved_indexes(request_path, request):
    """The positions a newer review took over (their `<id>.moved.<i>` exists)."""
    return {i for i in range(len(request_files(request)))
            if moved_path(request_path, i).exists()}


def waiting_indexes(request_path, request):
    """The positions that still wait on the human: neither answered, in the
    whole `<id>.verdict.json` or a `<id>.verdict.<n>.json`, nor moved. A page to
    read has none."""
    if verdict_path(request_path).exists() or is_read_only(request):
        return set()
    count = len(request_files(request))
    return set(range(count)) - answered_indexes(request_path, request) - moved_indexes(request_path, request)


def answered_indexes(request_path, request):
    """The positions, among the request's documents, that the human has
    answered in `<id>.verdict.<n>.json` files."""
    covered = set()
    for _, verdict in partial_verdicts(request_path, request):
        covered |= covered_indexes(verdict)
    return covered


def is_answered(request_path, request):
    """Whether the request is answered: its `<id>.verdict.json` exists, or the
    `<id>.verdict.<n>.json` files together cover every listed document. A
    page to read is answered from the moment it is written."""
    if verdict_path(request_path).exists() or is_read_only(request):
        return True
    count = len(request_files(request))
    return count > 1 and not waiting_indexes(request_path, request)


def whole_verdict(request_path, request):
    """The valid `<id>.verdict.json` beside the request, else None."""
    verdict = read_json(verdict_path(request_path))
    return verdict if verdict is not None and valid_verdict(verdict, request) else None


def handed_indexes(request_path, request):
    """The positions whose answer a waiter already handed on (its `.taken`
    marker exists), the whole `<id>.verdict.json` covering every position."""
    handed = set()
    if whole_verdict(request_path, request) is not None and taken_path(request_path, None).exists():
        handed |= set(range(len(request_files(request))))
    for n, verdict in partial_verdicts(request_path, request):
        if taken_path(request_path, n).exists():
            handed |= covered_indexes(verdict)
    return handed


def revision_path(request_path, index, number):
    """The `<id>.revision.<index>.<number>.json` file beside a request file."""
    name = Path(request_path).name.replace(".request.json", f".revision.{index}.{number}.json")
    return Path(request_path).with_name(name)


def marker_of(answer_path):
    """The `.taken` marker of an answer or revision file: its name with
    `.json` replaced by `.taken`."""
    answer_path = Path(answer_path)
    return answer_path.with_name(answer_path.name[: -len(".json")] + ".taken")


def answer_verdicts(request_path, request):
    """`{index: word}`: the verdict each answered document was first sent
    with, from `<id>.verdict.json` and the `<id>.verdict.<n>.json` files. An
    entry without its own `verdict` takes its answer's top-level one."""
    found = {}
    count = len(request_files(request))
    whole = whole_verdict(request_path, request)
    if whole is not None:
        entries = whole.get("files") or []
        for i in range(count):
            entry = entries[i] if i < len(entries) else {}
            found[i] = entry.get("verdict") or whole["verdict"]
    for _, verdict in partial_verdicts(request_path, request):
        for entry in verdict["files"]:
            found.setdefault(entry["index"], entry.get("verdict") or verdict["verdict"])
    return found


def revisions(request_path, request):
    """`[(index, number, verdict, path)]` for each valid
    `<id>.revision.<index>.<number>.json` beside the request, by index then
    number. A revision is valid when it is a well-formed answer whose one
    `files` entry carries the `index` its name gives, its number is 1 or more,
    and that document has an answer."""
    prefix = Path(request_path).name.replace(".request.json", ".revision.")
    answered = answer_verdicts(request_path, request)
    found = []
    for path in _beside(Path(request_path).parent, prefix, ".json"):
        named = _REVISION_NAME.search(path.name)
        if not named or path.name[: -len(named.group(0))] + ".revision." != prefix:
            continue
        index, number = int(named.group(1)), int(named.group(2))
        verdict = read_json(path)
        if (number < 1 or index not in answered or verdict is None or not _valid_partial(verdict, request)
                or len(verdict["files"]) != 1 or verdict["files"][0]["index"] != index):
            continue
        found.append((index, number, verdict, path))
    return sorted(found, key=lambda item: (item[0], item[1]))


def current_verdicts(request_path, request):
    """`{index: word}`: each answered document's verdict as it stands, its
    highest revision's, else its answer's."""
    current = answer_verdicts(request_path, request)
    for index, _, verdict, _ in revisions(request_path, request):
        current[index] = verdict["files"][0].get("verdict") or verdict["verdict"]
    return current


def untaken_revisions(request_path, request):
    """The positions with a revision no waiter has handed on yet."""
    return {index for index, _, _, path in revisions(request_path, request) if not marker_of(path).exists()}


READ_ONLY_REFUSAL = "This page is for reading; there is nothing to answer."


def is_read_only(request):
    """Whether the request is a page to read: `"read_only": true`, with nothing
    to answer. A request that could not be read yet is not."""
    return isinstance(request, dict) and request.get("read_only") is True


def is_revisable(request):
    """Whether the request stays open after every document is answered: it
    carries `"revisable": true`, or it is a page to read."""
    return request.get("revisable") is True or is_read_only(request)


def _answer_files(request_path, request):
    """The answer and revision files beside the request that count: the whole
    `<id>.verdict.json`, each valid `<id>.verdict.<n>.json`, each valid
    revision."""
    files = [verdict_path(request_path)] if whole_verdict(request_path, request) is not None else []
    files += [Path(request_path).with_name(Path(request_path).name.replace(".request.json", f".verdict.{n}.json"))
              for n, _ in partial_verdicts(request_path, request)]
    return files + [path for _, _, _, path in revisions(request_path, request)]


def _written_at(path):
    """When an answer or revision was written: its `at` when that is an ISO
    time, else the file's modification time; seconds since the epoch, or None
    when the file is gone."""
    verdict = read_json(path)
    at = verdict.get("at") if verdict else None
    if isinstance(at, str):
        try:
            stamp = datetime.fromisoformat(at)
            if stamp.tzinfo is not None:
                return stamp.timestamp()
        except ValueError:
            pass
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return None


def last_answered_at(request_path, request):
    """The time of the newest answer or revision of the request, or None."""
    times = [t for t in map(_written_at, _answer_files(request_path, request)) if t is not None]
    return max(times) if times else None


def _window_start(request_path, request):
    """When the `REVISE_SECONDS` window of an answered, revisable review
    starts: the time of its newest answer or revision, and for a page to read,
    when its request file was written; seconds since the epoch, None when
    there is none."""
    if is_read_only(request):
        try:
            return Path(request_path).stat().st_mtime
        except OSError:
            return None
    return last_answered_at(request_path, request)


_INDEXED = threading.local()


@contextlib.contextmanager
def _share_later_requests():
    """Inside the block, searches for later requests on this thread share what
    they read, so each request file of a review folder is read at most once by
    them: for a reading of many reviews, which takes the folder as one state."""
    held = getattr(_INDEXED, "held", None)
    _INDEXED.held = {} if held is None else held
    try:
        yield
    finally:
        _INDEXED.held = held


def _normalize_path(path):
    """`path` in the form two names of one document share."""
    return os.path.normcase(os.path.normpath(str(path)))


def _index_later(directory, vault, stamp):
    """`{document key: [(path, request)]}` over the request files of
    `directory`, holding at least each one with a timestamp later than
    `stamp`. A request file is read the first time a search reaches it."""
    held = getattr(_INDEXED, "held", None)
    state = None if held is None else held.get(directory)
    if state is None:
        unread = sorted(_beside(directory, "", ".request.json"), key=lambda path: path.name[:STAMP])
        state = ({}, unread)
        if held is not None:
            held[directory] = state
    index, unread = state
    while unread and unread[-1].name[:STAMP] > stamp:
        path = unread.pop()
        request = read_json(path)
        if request is None:
            continue
        for key in {_normalize_path(document) for document in _placed(request, vault)}:
            index.setdefault(key, []).append((path, request))
    return index


def _later_requests(request_path, request, only=None):
    """The request files, oldest first, with a later timestamp in the same
    folder that list one of this request's documents; with `only`, a set of
    positions, one of those documents. A page to read is later only for a page
    to read: it never replaces a review that asks for an answer."""
    stamp = Path(request_path).name[:STAMP]
    vault = vault_of_request(request_path)
    mine = _placed(request, vault, only)
    if not mine:
        return []
    index = _index_later(Path(request_path).parent, vault, stamp)
    found = {}
    for document in mine:
        for other, later in index.get(_normalize_path(document), ()):
            if other.name[:STAMP] > stamp and (is_read_only(request) or not is_read_only(later)):
                found[other] = later
    return sorted(found.items())


def _later_listing(request_path, request, only=None):
    """Whether a request with a later timestamp in the same folder lists one
    of this request's documents; with `only`, a set of positions, one of those
    documents."""
    return bool(_later_requests(request_path, request, only))


def seconds_until_aged(request_path, request):
    """The seconds until the answered review ends by its age, or None when age
    ends nothing."""
    if not (is_revisable(request) and is_answered(request_path, request)):
        return None
    newest = _window_start(request_path, request)
    if newest is None:
        return None
    left = newest + REVISE_SECONDS - time.time()
    return left if left > 0 else None


def changed_positions(request_path, request):
    """The positions whose current verdict is `changes`."""
    return {i for i, word in current_verdicts(request_path, request).items() if word == "changes"}


def next_version(request_path, request, now=None):
    """What follows a review whose human asked for changes: None when no
    document holds the verdict `changes`, or when `REVISE_SECONDS` have passed
    since the newest answer with no later request, unless the review is open
    and holds an answer or send nobody took; else `{"id": <id>}` of the
    newest later request that lists one of the documents asked to change, or
    `{"id": None}` while there is none. The state is read from the files
    beside the requests, so it holds across a restart of the review service."""
    changed = changed_positions(request_path, request)
    if not changed:
        return None
    later = _later_requests(request_path, request, changed)
    for _, body in reversed(later):
        if isinstance(body.get("id"), str) and body["id"]:
            return {"id": body["id"]}
    newest = last_answered_at(request_path, request)
    if (newest is not None and (time.time() if now is None else now) - newest >= REVISE_SECONDS
            and (closed_path(request_path).exists() or not holds_untaken(request_path, request))):
        return None
    return {"id": None}


def _placed(request, compass_vault, only=None):
    """The resolved paths of the documents a request lists, by the surface it
    names, else by every registered surface; with `only`, a set of positions,
    those documents alone."""
    surface = review_surfaces.named(request.get("surface"))
    found = []
    for position, name in enumerate(request_files(request)):
        if only is not None and position not in only:
            continue
        for candidate in _pick_resolvers(surface):
            listed = candidate.resolve({**request, "file": name}, compass_vault)
            if listed is not None:
                found.append(_resolve(listed))
                break
    return found


def is_closed(request_path, request, now=None):
    """Whether the review is closed (see the protocol above): its request file
    is gone or `<id>.closed` exists; a request that is not revisable once it
    is answered; a revisable one once it is answered and either newer reviews
    hold every one of its documents, or `REVISE_SECONDS` have passed since its
    newest answer or revision with every answer and send taken. No revision is
    written once it is closed. The answer is the `lifecycle` part of
    `review_state`."""
    return has_ended(request_path, request, now)


def open_answered(compass_vault, document, read_only=False):
    """`(path, request)` for every revisable request that lists `document`,
    has every document answered and is not closed yet. With `read_only`, the
    page-to-read requests among them only."""
    directory = review_dir(compass_vault)
    target = Path(document).resolve()
    found = []
    if not directory.is_dir():
        return found
    for path in sorted(directory.glob("*.request.json")):
        # A closed review is passed over unread.
        if closed_path(path).exists():
            continue
        request = read_json(path)
        if (request is None or not is_revisable(request) or not is_answered(path, request)
                or is_closed(path, request) or (read_only and not is_read_only(request))):
            continue
        if any(_same_path(listed, target) for listed in _placed(request, compass_vault)):
            found.append((path, request))
    return found


def find_request(compass_vault, request_id):
    """`(path, request)` of the request with exactly this id, answered or not,
    else None."""
    directory = review_dir(compass_vault)
    if not request_id or not directory.is_dir():
        return None
    for path in sorted(directory.glob("*.request.json")):
        request = read_json(path)
        if request is not None and request.get("id") == request_id:
            return path, request
    return None


def _pending_entries(compass_vault):
    """`(path, request)` for every request file not yet answered, oldest first."""
    directory = review_dir(compass_vault)
    if not directory.is_dir():
        return []
    out = []
    for path in sorted(directory.glob("*.request.json")):
        if closed_path(path).exists():
            continue
        request = read_json(path)
        if request is None or is_answered(path, request):
            continue
        out.append((path, request))
    return out


def pending(compass_vault):
    """Every request in the vault not yet answered, oldest first."""
    return [request for _, request in _pending_entries(compass_vault)]


def list_pages_to_read(compass_vault):
    """Every page to read in the vault that is still open, oldest first."""
    directory = review_dir(compass_vault)
    if not directory.is_dir():
        return []
    found = []
    for path in sorted(directory.glob("*.request.json")):
        request = read_json(path)
        if is_read_only(request) and not is_closed(path, request):
            found.append(request)
    return found


# The lifecycle states in which a document of the review has no answer.
WAITING_LIFECYCLES = ("requested", "open", "part_answered")


def taken_over_positions(request_path, request):
    """The positions a newer review holds: moved there, or listed by a later
    request, itself or as the record or page paired with it."""
    taken = moved_indexes(request_path, request)
    if _later_listing(request_path, request):
        taken |= {i for i in range(len(request_files(request)))
                  if _later_listing(request_path, request, set(unit_positions(request, i)))}
    return taken


def _is_replaced(request_path, request):
    """Whether later requests list the review's documents and newer reviews
    hold every one of them. A page to read is replaced by a later listing of any
    of its documents."""
    return (_later_listing(request_path, request)
            and (is_read_only(request)
                 or len(taken_over_positions(request_path, request)) == len(request_files(request))))


def _list_answering(request_path, request, answers, positions):
    """The files of `answers` that answer one of `positions`."""
    whole, everything = verdict_path(request_path), set(range(len(request_files(request))))
    return [path for path in answers
            if (everything if path == whole else covered_indexes(read_json(path) or {"files": []})) & positions]


def list_remaining(request_path, request):
    """`(positions, answers, sends)` of the documents no newer review holds:
    their positions, the answer and revision files that answer one of them,
    and the sends made on one of them as `(n, path)`, by `n` ascending."""
    left = set(range(len(request_files(request)))) - taken_over_positions(request_path, request)
    answers = _list_answering(request_path, request, _answer_files(request_path, request), left)
    sends = [(n, path) for n, path, body in send_files(request_path) if body["index"] in left]
    return left, answers, sends


def _has_untaken(answers, sends):
    """Whether no waiter has handed on one of `answers`, or the newest of
    `sends`."""
    return bool(sends) and not marker_of(sends[-1][1]).exists() or any(
        not marker_of(path).exists() for path in answers)


def holds_untaken(request_path, request):
    """Whether an answer or a send of the review is one nobody has taken."""
    return _has_untaken(_answer_files(request_path, request),
                        [(n, path) for n, path, _ in send_files(request_path)])


def _holds_open_note(request_path, positions):
    """Whether a note on one of the documents at `positions` waits on Compass."""
    return any(is_open_note(note) for i, path in notes_files(request_path) if i in positions
               for note in (read_notes(path) or {}).get("notes", []))


def holds_work_beside(request_path, request, documents):
    """Whether the answered review holds a document, outside `documents` and
    those a newer review holds, that is not done with: its verdict is not
    `approved`, a question or a note on it is open, nobody has taken an
    answer or a send on it, or a file that says so stays unreadable. A page to
    read holds no work."""
    if is_read_only(request):
        return False
    try:
        with deciding():
            return _finds_work_beside(request_path, request, documents)
    except FileUnreadable:
        return True


def _finds_work_beside(request_path, request, documents):
    vault = vault_of_request(request_path)
    targets = [Path(d).resolve() for d in documents]
    everything = set(range(len(request_files(request))))
    listed = {i for i in everything
              if any(_same_path(a, b) for a in _placed(request, vault, {i}) for b in targets)}
    left, answers, sends = list_remaining(request_path, request)
    left -= {j for i in listed for j in unit_positions(request, i)}
    current = current_verdicts(request_path, request)
    if (any(current.get(i) != "approved" for i in left) or _holds_open_note(request_path, left)
            or open_questions(vault, request_path, request, sorted(left))):
        return True
    mine = [(n, path) for n, path in sends if (read_json(path) or {}).get("index") in left]
    return _has_untaken(_list_answering(request_path, request, answers, left), mine)


def waits_on_human(request_path, request, lifecycle=None, held=None):
    """Whether the review waits on the human: a document of it has no answer,
    or, with every document answered and the review not over, a document no
    newer review took over holds an open question. `lifecycle` is its state
    when the caller has read it. A page to read never waits. `held` is that of
    `open_questions`."""
    if is_read_only(request):
        return False
    if lifecycle is None:
        lifecycle = review_state(request_path, request, only=("lifecycle",))["parts"]["lifecycle"]
    if lifecycle != "all_answered":
        return lifecycle in WAITING_LIFECYCLES
    taken_over = taken_over_positions(request_path, request)
    positions = [i for i in range(len(request_files(request))) if i not in taken_over]
    return bool(open_questions(vault_of_request(request_path), request_path, request, positions, held))


def read_review_title(request, review_id):
    """The title of a review on one line; a review with none is named by the
    file name of its first document."""
    title = request.get("title")
    if not isinstance(title, str) or not title.strip():
        files = request_files(request)
        title = Path(files[0]).name if files else review_id
    return " ".join(title.split())


def list_waiting_reviews(compass_vault, except_id=None):
    """`[{"id", "title"}]` for each review of the vault that waits on the
    human (see `waits_on_human`), newest request first. A review with no title
    is named by the file name of its first document, and a title is one line.
    `except_id` leaves one review out. The review folder is listed once and
    every rule that searches it reads that listing; the searches for later
    requests share what they read."""
    directory = review_dir(compass_vault)
    try:
        with os.scandir(directory) as entries:
            names = [entry.name for entry in entries]
    except OSError:
        return []
    present = set(names)
    found = []
    with listed_by(directory, _make_listing(names)), _share_later_requests():
        for name in names:
            if not name.endswith(".request.json"):
                continue
            # A closed review never waits, so it is not read.
            stem = name[: -len(".request.json")]
            if f"{stem}.closed" in present:
                continue
            path = directory / name
            request = read_json(path)
            review_id = request.get("id") if isinstance(request, dict) else None
            if not isinstance(review_id, str) or review_id == except_id:
                continue
            # With every document answered at once, only a page can still hold a question.
            if f"{stem}.verdict.json" in present and not any(
                    file.lower().endswith(".html") for file in request_files(request)):
                continue
            if not waits_on_human(path, request):
                continue
            try:
                sent = path.stat().st_mtime_ns
            except OSError:
                continue
            found.append((sent, review_id, read_review_title(request, review_id)))
    found.sort(reverse=True)
    return [{"id": review_id, "title": title} for _, review_id, title in found]


def cancel(compass_vault, request_id):
    """Withdraw the pending request whose id is exactly `request_id` by
    removing its request file, the changes record and claim beside it and the
    marks of its session; True when one was withdrawn."""
    for path, request in _pending_entries(compass_vault):
        if request_id and request.get("id") == request_id:
            changes_path(path).unlink(missing_ok=True)
            seen_path(path).unlink(missing_ok=True)
            stem = path.name[: -len(".request.json")]
            for mark in (owner_path(path), settled_path(path), path.with_name(stem + ".turn"),
                         path.with_name(stem + ".woke"), *path.parent.glob(glob.escape(stem) + ".waiter.*")):
                mark.unlink(missing_ok=True)
            try:
                _when_released(path.unlink)
            except FileNotFoundError:
                return False
            return True
    return False


def _same_path(a, b):
    return _normalize_path(a) == _normalize_path(b)


def request_files(request):
    """The paths a request lists, in order: its `files` entries, else its
    `file`."""
    entries = request.get("files")
    if isinstance(entries, list):
        names = [e.get("file") for e in entries if isinstance(e, dict) and isinstance(e.get("file"), str)]
        if names:
            return names
    return [request["file"]] if isinstance(request.get("file"), str) else []


def locate(compass_vault, request):
    """`(surface, [(rel, path)], surface_root)` for the documents `request`
    lists: the surface it names, each listed file with its resolved path, and
    the directory the listed paths are relative to. None when the request
    names no registered surface or a document cannot be placed."""
    surface = review_surfaces.named(request.get("surface"))
    rels = request_files(request)
    if surface is None or not rels:
        return None
    placed = [surface.resolve({**request, "file": rel}, compass_vault) for rel in rels]
    if any(path is None for path in placed):
        return None
    root = Path(placed[0])
    for _ in rels[0].split("/"):
        root = root.parent
    return surface, [(rel, Path(path).resolve()) for rel, path in zip(rels, placed)], root


def under_review(compass_vault, target):
    """The pending request that lists `target` among the documents the human
    has not answered, or None. A request naming no surface, or one that is not
    registered, is resolved by every registered surface."""
    target = Path(target).resolve()
    for path, request in _pending_entries(compass_vault):
        surface = review_surfaces.named(request.get("surface"))
        waiting = waiting_indexes(path, request)
        for i, name in enumerate(request_files(request)):
            if i not in waiting:
                continue
            for candidate in _pick_resolvers(surface):
                listed = candidate.resolve({**request, "file": name}, compass_vault)
                if listed is not None and _same_path(Path(listed).resolve(), target):
                    return request
    return None


class NotesError(Exception):
    """A notes command that cannot be carried out; the message says why."""


class FileUnreadable(NotesError):
    """A file of a review that is there and could not be read whole in every
    try; the message names it."""


class LockTimeout(NotesError):
    """Another writer held a turn past `LOCK_SECONDS`; nothing was written."""


def notes_path(request_path, index):
    """The `<id>.notes.<index>.json` file beside a request file."""
    name = Path(request_path).name.replace(".request.json", f".notes.{index}.json")
    return Path(request_path).with_name(name)


def read_notes(path):
    """The notes file at `path` as a dict, or None when it is absent, not yet
    whole JSON, or has no `notes` list. Inside `deciding()` None means absent
    alone."""
    return _read_present(path) if _is_deciding() else _notes_body(read_json(path))


def _notes_body(body):
    """`body` when it is a notes body, one with a `notes` list, else None."""
    return body if body is not None and isinstance(body.get("notes"), list) else None


def _read_present(path):
    """The notes body at `path`, None when there is no such file."""
    return _read_whole(path) if path.exists() else None


def notes_files(request_path):
    """`[(index, path)]` for each `<id>.notes.<index>.json` beside the request
    file, by index ascending."""
    prefix = Path(request_path).name.replace(".request.json", ".notes.")
    found = []
    for path in _beside(Path(request_path).parent, prefix, ".json"):
        named = _NOTES_NAME.search(path.name)
        if named and path.name[: -len(named.group(0))] + ".notes." == prefix:
            found.append((int(named.group(1)), path))
    return sorted(found)


def _temporary(path):
    """A temporary name beside `path`, unique to this writer."""
    return path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")


def _json_text(body):
    """`body` as JSON text; NotesError when the text holds a character UTF-8
    cannot encode (a lone surrogate)."""
    text = json.dumps(body, indent=2, ensure_ascii=False)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise NotesError(f"the text holds a character that cannot be stored ({error.reason})") from error
    return text


def _write_whole(path, body):
    """Write `body` as JSON to a temporary name unique to this writer, then
    rename it over `path`. NotesError when the text cannot be encoded, or when
    another process holds `path` open through every retry."""
    text = _json_text(body)
    tmp = _temporary(path)
    try:
        tmp.write_text(text, encoding="utf-8")
        try:
            _when_released(lambda: os.replace(tmp, path))
        except PermissionError as error:
            raise NotesError(f"{path.name} is held open by another process") from error
    finally:
        tmp.unlink(missing_ok=True)


def _write_new(path, body):
    """Create `path` holding `body` as JSON, whole from its first moment, only
    when no file of that name exists; FileExistsError when one does, and that
    file is left as it is."""
    text = _json_text(body)
    tmp = _temporary(path)
    try:
        tmp.write_text(text, encoding="utf-8")
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def _turn(path):
    """Hold the turn to write `path`: the empty file `<name>.lock` exists for
    as long as the block runs. A lock older than `LOCK_SECONDS` is a dead
    writer's and is taken over."""
    lock = path.with_name(path.name + ".lock")
    deadline = time.monotonic() + LOCK_SECONDS
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except (FileExistsError, PermissionError):
            try:
                if time.time() - lock.stat().st_mtime > LOCK_SECONDS:
                    lock.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise LockTimeout(f"{path.name} is being written by another process")
            time.sleep(0.02)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def _change_notes(path, change):
    """Read the whole notes file at `path` under its turn, apply `change(body)`
    and write it back whole."""
    _change_all([(path, change)])


def _read_whole(path):
    """The notes body at `path`, read again a few times while it is not yet
    whole; `FileUnreadable` when it stays absent or torn."""
    for attempt in range(READ_TRIES):
        body = _notes_body(_read_object(path))
        if body is not None or attempt == READ_TRIES - 1:
            break
        time.sleep(0.02)
    if body is None:
        raise FileUnreadable(f"{path.name} is absent or not yet whole")
    return body


def _change_all(changes):
    """Apply `change(body)` to each `(path, change)` as one command: every
    file's turn is held and every file is read and changed before the first is
    written, so a file that cannot be read leaves all of them as they were."""
    with contextlib.ExitStack() as held:
        for path, _ in sorted(changes, key=lambda item: str(item[0])):
            held.enter_context(_turn(path))
        bodies = []
        for path, change in changes:
            body = _read_whole(path)
            change(body)
            bodies.append((path, body))
        for path, body in bodies:
            _write_whole(path, body)


def _moment(text):
    """The UTC datetime of an ISO time text (a naive time is read as UTC), or
    None when `text` is not one."""
    try:
        if isinstance(text, str) and text.endswith("Z"):
            text = text[:-1] + "+00:00"
        when = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when.astimezone(timezone.utc)


def _time_order(message):
    """The sort key of a message: one whose time is not a readable ISO time
    first, by its text, then the rest by the moment they name."""
    at = message.get("at") if isinstance(message, dict) else None
    moment = _moment(at)
    if moment is None:
        return (0, datetime.min.replace(tzinfo=timezone.utc), str(at or ""))
    return (1, moment, "")


def _message_key(message):
    """What makes two messages one: the author and the time. A message with no
    author or no time has no such identity, so the whole message is its key and
    only an exact copy counts as the same message."""
    if not message.get("author") or not message.get("at"):
        return json.dumps(["whole", message], sort_keys=True, default=str)
    return json.dumps([message.get("author"), message.get("at")], sort_keys=True, default=str)


def merge_messages(*lists):
    """The union of message lists in time order. Every message of the first
    list is kept as it is; a message of a later list is added unless one with
    its author and time (or, lacking either, an exact copy) is already there.
    Messages of one time keep the order they arrived in."""
    merged, seen = [], set()
    for position, messages in enumerate(lists):
        for message in messages:
            key = _message_key(message) if isinstance(message, dict) else None
            if position == 0 or (key is not None and key not in seen):
                merged.append(message)
                seen.add(key)
    return sorted(merged, key=_time_order)


def _stamp_after(messages):
    """An ISO time later than every message in `messages` and not before now."""
    stamp = datetime.now(timezone.utc)
    for message in messages:
        latest = _moment(message.get("at")) if isinstance(message, dict) else None
        if latest is not None and latest >= stamp:
            stamp = latest + timedelta(microseconds=1)
    return stamp.isoformat(timespec="microseconds")


def _note_in(body, note_id):
    return next((n for n in body["notes"] if isinstance(n, dict) and n.get("id") == note_id), None)


def _locate_note(request_path, note_id):
    """The path of the notes file holding the note `note_id`. `FileUnreadable`
    when no file that can be read holds it and one cannot be read."""
    unread = None
    for _, path in notes_files(request_path):
        try:
            if _note_in(_read_whole(path), note_id) is not None:
                return path
        except FileUnreadable as error:
            unread = error
    raise unread or NotesError(f"no note {note_id!r} in the notes of this review")


def _append_message(note, text):
    note["messages"] = merge_messages(
        note.get("messages") or [],
        [{"author": "compass", "at": _stamp_after(note.get("messages") or []), "text": text}])


def reply(request_path, note_id, text):
    """Add `text` to the note as a message from Compass. Nothing else of the
    note changes."""
    def change(body):
        note = _note_in(body, note_id)
        if note is None:
            raise NotesError(f"no note {note_id!r} in the notes of this review")
        _append_message(note, text)
    _change_notes(_locate_note(request_path, note_id), change)


def notes_command(compass_vault, request_id, action):
    """Run `action(request_path)` on the review `request_id`. None when it was
    carried out, else why it could not be."""
    found = find_request(compass_vault, request_id)
    if found is None:
        return f"no review with id {request_id!r}"
    try:
        action(found[0])
    except (NotesError, OSError) as exc:
        return str(exc)
    return None


def progress_path(request_path):
    """The `<id>.progress.json` file beside a request file."""
    name = Path(request_path).name.replace(".request.json", ".progress.json")
    return Path(request_path).with_name(name)


def read_held_status(request_path):
    """`(path, status)` of Compass's latest status of the review, or None: the
    first `status` a notes file of the review holds, else
    `<id>.progress.json` when whole; `path` is the file that holds it."""
    for _, path in notes_files(request_path):
        notes = read_notes(path)
        status = notes.get("status") if notes else None
        if isinstance(status, dict) and status.get("state") in PROGRESS_STATES:
            return path, status
    path = progress_path(request_path)
    body = read_json(path)
    if isinstance(body, dict) and body.get("state") in PROGRESS_STATES:
        return path, body
    return None


def read_status_text(status):
    """The words of a status on one string, `""` when it has none."""
    text = status.get("text") if status else None
    return text.strip() if isinstance(text, str) else ""


def waiter_path(request_path, pid):
    """The `<id>.waiter.<pid>` mark of the waiting command that runs as `pid`."""
    name = Path(request_path).name.replace(".request.json", f".waiter.{pid}")
    return Path(request_path).with_name(name)


@contextlib.contextmanager
def mark_waiting(request_path):
    """Mark the review as having this process waiting on it, for the block. A
    mark that cannot be written leaves the wait running without one."""
    mark = waiter_path(request_path, os.getpid())
    with contextlib.suppress(OSError):
        mark.write_bytes(b"")
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            mark.unlink()


def has_live_waiter(request_path, but=None):
    """Whether something waits on this review: one of its waiter marks, other
    than that of the process `but`, names a process that runs."""
    prefix = Path(request_path).name.replace(".request.json", ".waiter.")
    pids = (path.name[len(prefix):] for path in _beside(Path(request_path).parent, prefix, ""))
    return any(pid.isdigit() and int(pid) != but and proctree.is_running(int(pid)) for pid in pids)


def _read_status_time(path, status):
    """When a status was written: its `at` when that is an ISO time with a
    zone, else the modification time of the file holding it; None when
    neither can be read."""
    at = status.get("at")
    if isinstance(at, str):
        try:
            stamp = datetime.fromisoformat(at)
            if stamp.tzinfo is not None:
                return stamp.timestamp()
        except ValueError:
            pass
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return None


def owner_path(request_path):
    """The `<id>.owner` file beside a request: the id of the Claude Code session
    that asked for the review, or that took it over."""
    name = Path(request_path).name.replace(".request.json", ".owner")
    return Path(request_path).with_name(name)


def read_owner(request_path, request=None):
    """The session that owns the review, `""` when none is recorded: the
    `<id>.owner` file, else the request's `session`."""
    try:
        held = owner_path(request_path).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        held = ""
    if held:
        return held
    request = read_json(request_path) if request is None else request
    session = request.get("session") if request else None
    return session if isinstance(session, str) else ""


def set_owner(request_path, session):
    """Record `session` as the owner of the review."""
    if session:
        _write_atomic(owner_path(request_path), session.encode("utf-8"))
        mark_owner(Path(request_path).parent, session)


_SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")


def mark_owner(directory, session, owns=True):
    """Write, or with `owns` False remove, the empty `tmp/owners/<session>`
    file beside the review folder `directory`. The turn hooks of a session start
    Python only while it is there. An id that is not a plain name is left
    unmarked."""
    if not isinstance(session, str) or not _SESSION_ID.fullmatch(session):
        return
    path = Path(directory).parent / OWNERS_NAME / session
    with contextlib.suppress(OSError):
        if not owns:
            path.unlink(missing_ok=True)
        elif not path.exists():
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"")


def turn_path(directory, session):
    """The `tmp/turns/<session>.json` record of a session, beside the review
    folder `directory`; None for an id that is not a plain name."""
    if not isinstance(session, str) or not _SESSION_ID.fullmatch(session):
        return None
    return Path(directory).parent / "turns" / f"{session}.json"


def read_turn(directory, session, now=None):
    """What the hooks of a session last recorded, as `{"running", "at",
    "started_at", "prior_started_at", "ended_at", "gone", "last"}`, or None
    with no record. `started_at` is when the running turn began and
    `prior_started_at` when the one before it began, None where the record has
    no such time. A `woken` record reads
    as running for `WAKE_GRACE_SECONDS`. `gone` is True once the session ended or
    its process no longer runs; `last` is the assistant's last words of the turn
    that ended."""
    path = turn_path(directory, session)
    body = read_json(path) if path else None
    if not isinstance(body, dict) or not isinstance(body.get("at"), (int, float)):
        return None
    state, at, pid = body.get("state"), float(body["at"]), body.get("pid")
    gone = state == "closed" or (type(pid) is int and pid > 0 and not proctree.is_running(pid))
    running = state == "running" or (
        state == "woken" and (time.time() if now is None else now) - at < WAKE_GRACE_SECONDS)
    times = {name: float(body[name]) if isinstance(body.get(name), (int, float)) else None
             for name in ("started_at", "prior_started_at", "ended_at")}
    return {"running": running, "at": at, "gone": gone, **times,
            "last": body.get("last") if isinstance(body.get("last"), str) else ""}


def write_turn(directory, session, state, pid=None, last="", prompted=False, stopped=False):
    """Record the turn of a session: `state` is `running`, `woken`, `ended` or
    `closed`, `pid` the Claude Code process when it is known, `last` the
    assistant's last words of a turn that ended. A change of state is also
    written to `<id>.turn` of each review the session owns, so that whatever
    watches the review folder reads the review again. `stopped` marks a turn
    that ended and left background work running; `prompted` marks a prompt of
    the human, which after such a turn begins a new one."""
    path = turn_path(directory, session)
    if path is None:
        return
    before = read_json(path)
    before = before if isinstance(before, dict) else {}
    now = time.time()
    if (state == "ended" and before.get("state") == "woken" and isinstance(before.get("at"), (int, float))
            and now - before["at"] < SAME_STOP_SECONDS):
        return
    busy = state in ("running", "woken")
    started, prior = before.get("started_at"), before.get("prior_started_at")
    ended = before.get("ended_at") if busy else now
    stopped_at = now if stopped else before.get("stopped_at") if busy else None
    # A turn begins when the session stops being idle. A session whose turn ended and left
    # background work running is idle too.
    over = prompted and stopped_at is not None
    if busy and (before.get("state") not in ("running", "woken") or over
                 or (state == "woken" and stopped_at is not None)):
        if over:
            ended = stopped_at
        started, prior, stopped_at = now, started, None
    body = {"state": state, "at": now, "started_at": started, "prior_started_at": prior, "ended_at": ended,
            "stopped_at": stopped_at, "pid": pid if pid else before.get("pid"),
            "last": last or before.get("last") or ""}
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(path, json.dumps(body).encode("utf-8"))
    if before.get("state") == state:
        return
    for request_path, _ in list_reviews_of(directory, session):
        with contextlib.suppress(OSError):
            _write_atomic(request_path.with_name(request_path.name.replace(".request.json", ".turn")),
                          state.encode("ascii"))


def _open_requests(directory):
    """`(path, request)` of each review of `directory` that waits on an answer
    and has not ended."""
    for path in _beside(directory, "", ".request.json"):
        request = read_json(path)
        if request is None or is_read_only(request) or _lifecycle(path, request, None, False) in ENDED_LIFECYCLES:
            continue
        yield path, request


def list_reviews_of(directory, session):
    """The `(request_path, request)` of each open review that `session` owns."""
    if not session:
        return []
    return [(path, request) for path, request in _open_requests(directory) if read_owner(path, request) == session]


def adopt_orphans(directory, session):
    """Make `session` the owner of each open review whose owning session is
    gone."""
    for path, request in list(_open_requests(directory)):
        owner = read_owner(path, request)
        if owner and owner != session:
            turn = read_turn(directory, owner)
            if turn and turn["gone"]:
                set_owner(path, session)


def count_pending_hand_on(request_path, request):
    """`(send, answers)`: the number of the newest send no waiter has handed
    on, 0 for none, and how many answers and revisions none has."""
    sends = send_files(request_path)
    newest = sends[-1][0] if sends and not marker_of(sends[-1][1]).exists() else 0
    return newest, sum(1 for path in _answer_files(request_path, request) if not marker_of(path).exists())


def find_handoff(request_path, request, answered_at):
    """`(review id, title)` of the review this one waits behind, or None: the
    newest review that the same session asked for after the answer at
    `answered_at` and that holds a document with no answer."""
    session = read_owner(request_path, request)
    if not session or answered_at is None:
        return None
    others = sorted(Path(request_path).parent.glob("*.request.json"), reverse=True)
    stamp = Path(request_path).name[:STAMP]
    for other_path in others:
        if other_path.name[:STAMP] < stamp:
            break
        if other_path.name == Path(request_path).name:
            continue
        try:
            if other_path.stat().st_mtime < answered_at:
                continue
        except OSError:
            continue
        other = read_json(other_path)
        if other is None or is_read_only(other) or read_owner(other_path, other) != session:
            continue
        with listed_by(other_path.parent, lambda prefix, suffix: (
                path.name for path in other_path.parent.glob(glob.escape(prefix) + "*" + suffix))):
            lifecycle = _lifecycle(other_path, other, None, True)
        if lifecycle not in WAITING_LIFECYCLES:
            continue
        review_id = other_path.name[: -len(".request.json")]
        return review_id, read_review_title(other, review_id)
    return None


def _find_newest_marker(paths):
    """The newest time the `.taken` marker of one of `paths` was written, or None."""
    times = []
    for path in paths:
        with contextlib.suppress(OSError):
            times.append(marker_of(path).stat().st_mtime)
    return max(times, default=None)


def gather_facts(request_path, request, now=None, held=None):
    """What `judge` reads, gathered from the files beside the request, and
    what a page shows with its word: `(facts, extra)`."""
    held = held or read_held_status(request_path)
    status = None
    if held:
        status = {"state": held[1].get("state"), "at": _read_status_time(*held),
                  "after_send": held[1].get("after_send"), "after_answers": held[1].get("after_answers")}
    left, answers, sends = list_remaining(request_path, request)
    taken = [(n, path) for n, path in sends if marker_of(path).exists()]
    words = ([word for i, word in current_verdicts(request_path, request).items() if i in left]
             if answers else [])
    facts = {
        "now": time.time() if now is None else now,
        "status": status,
        "newest_send": sends[-1][0] if sends else 0,
        "taken_send": max((n for n, _ in taken), default=0),
        "answers": len(answers),
        "taken_answers": sum(1 for path in answers if marker_of(path).exists()),
        "verdict": ("changes" if "changes" in words else "approved") if answers else None,
        "answered_at": max((t for t in map(_written_at, answers) if t is not None), default=None),
        "asked_at": max((t for t in map(_written_at, answers + [path for _, path in sends[-1:]])
                         if t is not None), default=None),
        "ended": has_ended(request_path, request, now),
        "send_taken_at": _find_newest_marker([path for _, path in taken]),
        "answer_taken_at": _find_newest_marker(answers),
        "open_notes": False,
        "followed": not left,
        "settled": False,
        "handoff": False,
        "waiter": False,
        "turn": None,
    }
    extra = {"text": read_status_text(held[1]) if held else "", "step": None, "of": None, "handoff": None, "last": ""}
    if held and held[1].get("state") == "working":
        extra.update(step=held[1].get("step"), of=held[1].get("of"))
    if not sends and not answers:
        return facts, extra
    facts["open_notes"] = _holds_open_note(request_path, left)
    facts["waiter"] = has_live_waiter(request_path)
    mark = read_json(settled_path(request_path))
    facts["settled"] = bool(mark) and all(
        type(mark.get(name)) is int and mark[name] >= facts[field]
        for name, field in (("send", "taken_send"), ("answers", "taken_answers")))
    if facts["verdict"] == "changes":
        found = find_handoff(request_path, request, facts["answered_at"])
        facts["handoff"] = found is not None
        extra["handoff"] = found
    turn = read_turn(Path(request_path).parent, read_owner(request_path, request), facts["now"])
    if turn:
        extra["last"] = " ".join(turn.pop("last").split())[:LAST_WORDS_CHARS]
        facts["turn"] = turn
    return facts, extra


def judge(facts):
    """`(state, again)` of Compass on a review from `facts` (see
    `gather_facts`): `working`, `taken`, `done`, `stopped`, `handed_off`,
    `session_gone`, `unheard` or `rest` (nothing left to do), or None where the
    status file says it all; `again` is the seconds after which the passing of
    time alone may change the answer. A review that is over never reads
    `working`: it reads `rest` in its place. `judgeFacts` in `machine.js` is
    the same rule."""
    state, again = _judge_work(facts)
    status = facts["status"]
    claims = state == "working" or (state is None and bool(status) and status["state"] == "working")
    if facts["ended"] and claims:
        return "rest", None
    return state, again


def _turn_works_on(facts, taken_at):
    """Whether the running turn of the owning session works on this review:
    Compass wrote a `working` status during the turn, or the turn is the first
    one begun after the newest answer or send. Where the record does not say
    which turn is the first, it is a turn begun after them with no turn ended
    since they were handed on."""
    status, turn = facts["status"], facts["turn"]
    ended, started = turn["ended_at"], turn["started_at"]
    since = ended if started is None else started
    if status and status["state"] == "working" and (
            since is None or (status["at"] is not None and status["at"] >= since)):
        return True
    asked, prior = facts["asked_at"], turn["prior_started_at"]
    if started is not None and asked is not None:
        if started < asked:
            return False
        if prior is not None:
            return prior < asked
    return taken_at is None or ended is None or ended < taken_at


def _judge_work(facts):
    """`(state, again)` of `judge` for a review whether or not it is over."""
    now, status, turn = facts["now"], facts["status"], facts["turn"]
    if facts["followed"] or (not facts["newest_send"] and not facts["answers"]):
        return None, None
    running = bool(turn) and turn["running"] and now - turn["at"] < TURN_QUIET_SECONDS
    pending = facts["newest_send"] > facts["taken_send"] or facts["answers"] > facts["taken_answers"]
    if not pending and status and status["state"] == "done" and _covers(status, facts):
        return None, None
    if facts["handoff"] and not pending:
        return "handed_off", RECHECK_SECONDS
    if pending:
        if not turn or facts["waiter"]:
            return None, RECHECK_SECONDS if turn else None
        if turn["gone"]:
            return "session_gone", None
        return (None, RECHECK_SECONDS) if running else ("unheard", None)
    if facts["settled"]:
        return ("rest" if (facts["answer_taken_at"] or 0) >= (facts["send_taken_at"] or 0) else "done"), None
    taken = [t for t in (facts["send_taken_at"], facts["answer_taken_at"]) if t is not None]
    taken_at = max(taken, default=None)
    if not turn:
        if not status or status["state"] != "working" or not facts["answers"]:
            return None, None
        since = [t for t in (status["at"], facts["answered_at"], taken_at) if t is not None]
        left = max(since, default=now) + STALL_SECONDS - now
        if left > 0:
            return None, left
        return (None, RECHECK_SECONDS) if facts["waiter"] else ("stopped", None)
    if turn["gone"]:
        return (None, RECHECK_SECONDS) if facts["waiter"] else ("session_gone", None)
    if running and _turn_works_on(facts, taken_at):
        return "working", RECHECK_SECONDS
    if taken_at is None:
        return None, RECHECK_SECONDS if running else None
    ended = turn["at"] if turn["running"] and not running else turn["ended_at"]
    if ended is None or ended < taken_at:
        if running:
            return "taken", RECHECK_SECONDS
        left = taken_at + STALL_SECONDS - now
        return ("taken", left) if left > 0 else ("stopped", None)
    if (facts["answer_taken_at"] or 0) >= (facts["send_taken_at"] or 0):
        return ("stopped" if facts["verdict"] == "changes" else "rest"), None
    return ("stopped" if facts["open_notes"] else "done"), None


def settled_path(request_path):
    """The `<id>.settled` file beside a request: the newest send and the count of
    answers that a turn of the owning session finished."""
    name = Path(request_path).name.replace(".request.json", ".settled")
    return Path(request_path).with_name(name)


def settle(directory, session):
    """Mark, for each open review of `session`, what the turn that just ended
    finished: a round whose notes all have an answer, or an approval. A later
    turn of the session reads that review as finished. A review with a file that
    stays unreadable is not marked."""
    for path, request in list_reviews_of(directory, session):
        try:
            with deciding():
                facts = gather_facts(path, request)[0]
        except FileUnreadable:
            continue
        if judge(facts)[0] in ("done", "rest"):
            with contextlib.suppress(OSError):
                _write_atomic(settled_path(path), json.dumps(
                    {"send": facts["taken_send"], "answers": facts["taken_answers"]}).encode("ascii"))


def _covers(status, facts):
    """Whether a `done` status was written after every send and answer handed on."""
    for field, count in (("after_send", facts["taken_send"]), ("after_answers", facts["taken_answers"])):
        seen = status.get(field)
        if type(seen) is int and seen < count:
            return False
    return True


def judge_status(request_path, request=None, now=None, held=None):
    """`(shown, again)`: what a page is told of Compass on this review, and the
    seconds after which it may change with no file changing. `shown` is the
    stored status where `judge` has nothing to add, else
    `{"state", "text", "step", "of", "after_send", "after_answers"}` with the
    judged state, `last` (the last words of a turn that ended) and, for
    `handed_off`, `waiting_on` and `title`. None with neither."""
    held = held or read_held_status(request_path)
    if request is None:
        request = read_json(request_path)
    if request is None or is_read_only(request):
        return (held[1] if held else None), None
    facts, extra = gather_facts(request_path, request, now, held)
    state, again = judge(facts)
    if state is None:
        return (held[1] if held else None), again
    shown = {"state": state, "text": extra["text"], "step": extra["step"], "of": extra["of"],
             "after_send": facts["newest_send"], "after_answers": facts["answers"], "judged": True}
    if state in ("stopped", "session_gone", "handed_off"):
        shown["last"] = extra["text"] or extra["last"]
    if state == "handed_off":
        shown["waiting_on"], shown["title"] = extra["handoff"]
    return shown, again


# The table state whose message words each judged state that waits on the human.
_WAITING_STATES = {"stopped": ("send", "stopped"), "session_gone": ("agent", "session_gone"),
                   "handed_off": ("send", "handed_off"), "unheard": ("send", "saved_unheard")}


def word_status(shown, machine=None):
    """What a page says of a `shown` status that waits on the human (`stopped`,
    `session_gone`, `handed_off` or `unheard`), or None for any other.
    `statusWords` in `machine.js` words it the same way."""
    key = _WAITING_STATES.get(shown.get("state") if shown else None)
    if key is None:
        return None
    if key == ("send", "handed_off"):
        return f"Waiting for your answer in {str(shown.get('title') or '').rstrip('.')}."
    machine = machine or load_machine()
    words = next(s["message"] for s in machine["states"] if (s["part"], s["id"]) == key)
    last = shown.get("last")
    return f"{words} Last words: {last}" if last else words


def read_shown_status(request_path, request=None, now=None, held=None):
    """What a page is told of Compass on this review, or None (see `judge_status`)."""
    return judge_status(request_path, request, now, held)[0]


def working_text(request_path):
    """The text of Compass's `working` status of the review, `""` when it has
    none, or None when Compass reports no work under way. A review that is over
    gives the text of its stored status, which its bar shows while it waits for
    the next version."""
    if has_ended(request_path):
        held = read_held_status(request_path)
        status = held[1] if held else None
    else:
        status = read_shown_status(request_path)
    if not status or status.get("state") != "working":
        return None
    return read_status_text(status)


def _has_notes(files):
    """Whether any notes file of `files`, `[(index, path)]`, holds a note that
    is not deleted, the anchor a tour step needs."""
    return any(_kept_notes(read_notes(path)) for _, path in files)


@deciding()
def set_progress(request_path, state, text, step=None, of=None):
    """Store Compass's status in every notes file of the review; a review with
    no notes file yet takes it, in `<id>.progress.json`, only once a document
    holds the verdict `changes` or any document is answered."""
    if state not in PROGRESS_STATES:
        raise NotesError(f"the state is one of {', '.join(PROGRESS_STATES)}, got {state!r}")
    if (step is None) != (of is None) or any(v is not None and v < 1 for v in (step, of)):
        raise NotesError("--step and --of go together and count from 1")
    files = notes_files(request_path)
    if not files:
        request = read_json(request_path)
        if request is None or not current_verdicts(request_path, request):
            raise NotesError("this review has no notes file yet")
    elif state == "done" and is_revision(request_path) and _has_notes(files) and not any(
            (read_notes(path) or {}).get("tour_stored") is True for _, path in files):
        raise NotesError(
            "this review revises a document an earlier review listed, and no tour is stored for it: write one tour "
            "step for each change, naming what changed and why, add a step saying what stayed the same, "
            "then store it with `compass review --tour <id> <steps.json>` before reporting done")
    request = read_json(request_path)
    handed = _taken_answers(request_path, request) if request is not None else 0
    status = {"state": state, "text": text, "step": step, "of": of, "after_send": _newest_taken_send(request_path),
              "after_answers": handed, "at": datetime.now(timezone.utc).isoformat()}
    done = [count for count in (_count_answers_done(held) for _, held in _statuses(request_path)) if count]
    if state == "working" and done:
        status["answers_done"] = max(done)
    if files:
        _change_all([(path, lambda body: body.update(status=dict(status))) for _, path in files])
    else:
        _write_whole(progress_path(request_path), dict(status))


def _sentences(text):
    return [part for part in _SENTENCE_END.split(text.strip()) if part]


def _tour_step(step):
    """The stored form of a tour step: its note and card when it names them,
    and its text."""
    out = {key: step[key] for key in ("note", "card") if isinstance(step.get(key), str)}
    out["text"] = step["text"].strip()
    return out


def page_cards(request_path):
    """`{position: {card id}}` for each listed document of the review that is an
    `.html` page that can be read: the `data-card-id` values it holds."""
    request = read_json(request_path)
    located = locate(vault_of_request(request_path), request) if request is not None else None
    cards = {}
    for position, (rel, path) in enumerate(located[1] if located else []):
        if not rel.lower().endswith(".html"):
            continue
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        cards[position] = {html.unescape(m.group(1) if m.group(1) is not None else m.group(2))
                           for m in _CARD_ID.finditer(text)}
    return cards


@deciding()
def set_tour(request_path, steps):
    """Store the tour. A step is `{"note"?, "card"?, "text"}` and names a note
    of the review, a card of one of the review's pages, or both, the card then
    on the page of the note's document. Each step is stored, in order, in the
    notes file of the document that holds it (the file is created for a page
    that has none yet), and every notes file gets the same `tour_plan`. A step
    that is malformed, names a note or card that does not exist, a card on
    another page than its note, a card that more than one page holds with no
    note to choose between them, or runs past `TOUR_STEP_SENTENCES` sentences
    refuses the whole tour and the stored one stays."""
    if not isinstance(steps, list) or not steps:
        raise NotesError("the tour is a non-empty list of {note, card, text} steps")
    owner = {}
    for index, path in notes_files(request_path):
        body = read_notes(path)
        for note in (body or {"notes": []})["notes"]:
            if isinstance(note, dict) and isinstance(note.get("id"), str):
                owner.setdefault(note["id"], index)
    cards = None
    clean, plan = [], []
    for number, step in enumerate(steps, 1):
        if (not isinstance(step, dict) or not isinstance(step.get("text"), str) or not step["text"].strip()
                or any(key in step and not (isinstance(step[key], str) and step[key]) for key in ("note", "card"))
                or not ("note" in step or "card" in step)):
            raise NotesError(f"tour step {number} needs a text and a note, a card or both")
        if "note" in step and step["note"] not in owner:
            raise NotesError(f"tour step {number} names the note {step['note']!r}, which does not exist")
        if len(_sentences(step["text"])) > TOUR_STEP_SENTENCES:
            raise NotesError(f"tour step {number} has more than {TOUR_STEP_SENTENCES} sentences")
        index = owner.get(step.get("note"))
        if "card" in step:
            if cards is None:
                cards = page_cards(request_path)
            holders = [at for at, held in sorted(cards.items()) if step["card"] in held]
            if not holders:
                raise NotesError(f"tour step {number} names the card {step['card']!r}, which no page of this review holds")
            if index is not None and index not in holders:
                raise NotesError(f"tour step {number} names the card {step['card']!r}, "
                                 f"which is not on the page of the note {step['note']!r}")
            if index is None and len(holders) > 1:
                raise NotesError(f"tour step {number} names the card {step['card']!r}, which several pages hold: "
                                 "name a note too, to say which page")
            if index is None:
                index = holders[0]
        clean.append((index, _tour_step(step)))
        plan.append(index)
    held = {index for index, _ in notes_files(request_path)}
    for index in sorted(set(plan) - held):
        _write_page(request_path, index, lambda body: None)
    _change_all([(path, lambda body, mine=[step for at, step in clean if at == index]:
                  body.update(tour=mine, tour_stored=True, tour_plan=list(plan)))
                 for index, path in notes_files(request_path)])


def propose_move(request_path, note_id, card_id):
    """Ask in the note whether it should move to card `card_id`. The anchor
    stays; the move is written when the human accepts it on the page."""
    def change(body):
        note = _note_in(body, note_id)
        if note is None:
            raise NotesError(f"no note {note_id!r} in the notes of this review")
        proposal = {"card_id": card_id, "at": _stamp_after(note.get("messages") or [])}
        note["proposal"] = proposal
        _append_message(note, f"Should this note move to the card {card_id}? "
                              "Accept the move on the page and it moves; until then it stays where it is.")
    _change_notes(_locate_note(request_path, note_id), change)


def _messages_of(note):
    messages = note.get("messages")
    return messages if isinstance(messages, list) else []


def _removed_of(*notes):
    """The `{"author", "at"}` entries of the notes' `removed` lists, each once,
    in the order first met."""
    found, seen = [], set()
    for note in notes:
        entries = note.get("removed") if isinstance(note, dict) else None
        for entry in entries if isinstance(entries, list) else []:
            if not (isinstance(entry, dict) and isinstance(entry.get("author"), str) and entry["author"]
                    and isinstance(entry.get("at"), str) and entry["at"]):
                continue
            key = _message_key(entry)
            if key not in seen:
                seen.add(key)
                found.append({"author": entry["author"], "at": entry["at"]})
    return found


def _without_removed(messages, removed):
    """`messages` less each one whose author and time `removed` names."""
    gone = {_message_key(entry) for entry in removed}
    return [m for m in messages if not (isinstance(m, dict) and m.get("author") and m.get("at")
                                        and _message_key(m) in gone)]


def _first_keys(have, note):
    """The author and time (`_message_key`) of the first message of each of two
    notes that neither deleted, None for a note that has none."""
    removed = _removed_of(have, note)
    firsts = [next(iter(_without_removed(merge_messages([], _messages_of(n)), removed)), None) for n in (have, note)]
    return [None if first is None else _message_key(first) for first in firsts]


def _anchor_of(note):
    return note["anchor"] if isinstance(note.get("anchor"), dict) else {}


def _same_note(have, note):
    """Whether a page's note and a file's note are one note: the same first
    message that neither deleted, or, when one of them has none, the same card
    and quote."""
    firsts = _first_keys(have, note)
    if None not in firsts:
        return firsts[0] == firsts[1]
    return all(_anchor_of(have).get(k) == _anchor_of(note).get(k) for k in ("card_id", "quote"))


def _share_words(have, note):
    """Whether two notes have the same first message that neither deleted."""
    first, other = _first_keys(have, note)
    return first is not None and first == other


def _is_same_empty_mark(have, note):
    """Whether a file's note holds no message and marks what a page's note
    marks: the whole anchor but `spot`, which the page works out at each save. A
    deleted one is no mark of a note that is not deleted."""
    def mark(n):
        return {k: v for k, v in _anchor_of(n).items() if k != "spot"}

    return (_first_keys(have, note)[0] is None and mark(have) == mark(note)
            and (note.get("deleted") is True or have.get("deleted") is not True))


def _find_stored(note, held, used, rules):
    """The id of the first note of `held`, `{file id: note}`, that is a page's
    note by the first of `rules` that finds one, or None. Ids in `used` are left
    out."""
    return next((file_id for is_same in rules for file_id, have in held.items()
                 if file_id not in used and is_same(have, note)), None)


def _keeps_id(note, held, given, loaded, made):
    """Whether a page's note with no id of its own in the file is stored under
    the id the page gave it: the id is not in `given`, those of the page's other
    notes, and `held` has no note there, or this one. With `loaded` a note there
    is this one when the page was loaded with it or its first message is the
    same. Without, one that is this one by its card and quote alone gives way to
    one with this note's words, and is not of `made`, the notes of other pages."""
    have = held.get(note["id"])
    if note["id"] in given or have is None:
        return note["id"] not in given
    if loaded is not None:
        return note["id"] in loaded or _share_words(have, note)
    return _share_words(have, note) or (note["id"] not in made and _same_note(have, note)
                                        and _find_stored(note, held, given, (_share_words,)) is None)


def _fresh_note_id(taken):
    """The id `n<k>` one past the highest number among `taken`."""
    numbers = [int(found.group(1)) for found in (re.fullmatch(r"n(\d+)", str(i)) for i in taken) if found]
    return f"n{max(numbers, default=0) + 1}"


def page_ids(body, view):
    """`{page id: file id}` of the page `view`, as `page_ids` of the notes `body`
    holds it."""
    held = body.get("page_ids")
    ids = held.get(view) if isinstance(held, dict) else None
    return {k: v for k, v in ids.items() if isinstance(v, str)} if isinstance(ids, dict) else {}


def _keep_page_ids(body, view, ids):
    """Hold `ids` as the `page_ids` of `view` when they changed. The page that
    gained an id last is the last one held. Of the pages before the last
    `PAGES_KEPT`, those with a note that holds no message stay: nothing else tells
    whose such a note is."""
    if ids == page_ids(body, view):
        return
    held = body.get("page_ids")
    pages = [*((k, v) for k, v in (held.items() if isinstance(held, dict) else ()) if k != view), (view, ids)]
    bare = {n["id"] for n in body["notes"] if isinstance(n, dict) and isinstance(n.get("id"), str)
            and n.get("deleted") is not True and _first_keys(n, n)[0] is None}
    body["page_ids"] = {k: v for at, (k, v) in enumerate(pages) if at >= len(pages) - PAGES_KEPT
                        or not bare.isdisjoint(page_ids({"page_ids": {k: v}}, k).values())}


def _made_elsewhere(body, view):
    """The ids of the notes that were made on a page with a name other than `view`."""
    held = body.get("page_ids")
    return {file_id for name in (held if isinstance(held, dict) else ()) if name not in ("", view)
            for file_id in page_ids(body, name).values()}


def _name_note(body, view, note_id, sent=(), loaded=None):
    """The file's id of the note a page calls `note_id`: the one `page_ids`
    holds, else the page's own. A note the page made and no save stored, which
    comes along in `sent`, is claimed as a save claims it and added to `body`
    when no note there is it."""
    ids = page_ids(body, view)
    mine = [n for n in sent if isinstance(n, dict) and n.get("id") == note_id]
    if note_id in ids or note_id in (loaded or ()) or not mine:
        return ids.get(note_id, note_id)
    claimed, _ = _claim_note_ids(ids, mine[:1], {}, body["notes"], loaded, _made_elsewhere(body, view))
    if _note_in(body, claimed[0]["id"]) is None:
        body["notes"] = [*body["notes"], claimed[0]]
    _keep_page_ids(body, view, ids)
    return claimed[0]["id"]


def _is_contradicted(have, note):
    """Whether two notes each have a first message, and not the same one."""
    first, other = _first_keys(have, note)
    return None not in (first, other) and first != other


def _claim_note_ids(id_map, notes, bases, file_notes, loaded=None, made=frozenset()):
    """`(notes under the file's ids, {file id: base})`. A page note that does not
    keep its id (`_keeps_id`; two pages number their notes alike) gets the id the
    file holds it under (`_find_stored`), else a fresh one, recorded in `id_map`.

    `loaded` holds the ids of the notes the page was loaded with. Such a page is
    known by them and by `id_map`, which gains every note made on it: any other
    note is not in the file, unless one there has its first message. With no
    `loaded`, a note is told by its words and its place, one of `made`, the notes
    made on other pages, by its words alone, and `id_map` gains the notes stored
    under another id."""
    held = {n["id"]: n for n in file_notes if isinstance(n, dict) and isinstance(n.get("id"), str)}
    taken = set(held) | set(id_map.values()) | {n["id"] for n in notes}
    given = set(id_map.values())
    kept = {n["id"] for n in notes if n["id"] not in id_map and _keeps_id(n, held, given, loaded, made)}
    used = given | kept
    claimed, claimed_bases = [], {}
    for note in notes:
        frame_id = note["id"]
        file_id = id_map.get(frame_id, frame_id)
        if frame_id not in id_map and frame_id not in kept:
            file_id = _find_stored(note, held, used, (_share_words,))
            if file_id is None and loaded is None:
                file_id = _find_stored(note, held, used | made, (_is_same_empty_mark,))
            file_id = file_id or _fresh_note_id(taken)
            taken.add(file_id)
            used.add(file_id)
            id_map[frame_id] = file_id
        elif loaded is not None and frame_id not in loaded:
            id_map[frame_id] = file_id
        claimed_bases[file_id] = bases.get(frame_id)
        claimed.append(note if file_id == frame_id else {**note, "id": file_id})
    return claimed, claimed_bases


# What a page works out for the anchor of a note each time it saves it.
_WORKED_OUT = ("slide_id", "spot")


def _is_same_value(key, one, other):
    """Whether two values of the field `key` of a note are one to the person: an
    anchor is, whatever the page worked out for it."""
    if key == "anchor" and isinstance(one, dict) and isinstance(other, dict):
        one, other = ({k: v for k, v in anchor.items() if k not in _WORKED_OUT} for anchor in (one, other))
    return one == other


def _merge_notes(file_notes, page_notes, bases, changed_by=None):
    """The file's notes with the page's applied. A note keeps every field the
    file holds, takes the page's value for each field the person changed on the
    page, keeps the messages of both less those either side's `removed` names
    and, once deleted, stays deleted. A field was changed when `changed_by`,
    `{file id: field names}`, names it or does not hold the note, and its value
    is not that of the note's base, when there is one. An anchor that was not
    changed is taken too when the file's marks the same place, for what the page
    worked out."""
    merged = list(file_notes)
    at = {n["id"]: i for i, n in enumerate(merged) if isinstance(n, dict) and isinstance(n.get("id"), str)}
    for note in page_notes:
        if note["id"] not in at:
            at[note["id"]] = len(merged)
            merged.append(note)
            continue
        have = merged[at[note["id"]]]
        base = bases.get(note["id"])
        named = (changed_by or {}).get(note["id"], note)
        changed = {k: v for k, v in note.items() if k in named
                   and (not base or k not in base or not _is_same_value(k, base[k], v))}
        if "anchor" in note and "anchor" in have and _is_same_value("anchor", have["anchor"], note["anchor"]):
            changed["anchor"] = note["anchor"]
        removed = _removed_of(have, note)
        one = {
            **have, **changed,
            "deleted": have.get("deleted") is True or note.get("deleted") is True,
            "messages": _without_removed(merge_messages(_messages_of(have), _messages_of(note)), removed),
        }
        if removed:
            one["removed"] = removed
        merged[at[note["id"]]] = one
    return merged


def _require(valid, what):
    """Refuse a page value of the wrong shape with NotesError."""
    if not valid:
        raise NotesError(what)


def _listed_document(request_path, index):
    """`(review id, file)` of the document at position `index` of a request."""
    request = read_json(request_path)
    files = request_files(request) if request is not None else []
    if type(index) is not int or not 0 <= index < len(files):
        raise NotesError(f"{Path(request_path).name} lists no document {index}")
    return request.get("id"), files[index]


def _write_page(request_path, index, change):
    """Apply `change(body)` to the notes file of one document under its turn,
    creating the body when there is no file, and return the body read back. A
    `change` that returns False leaves the file as it is."""
    review_id, file = _listed_document(request_path, index)
    path = notes_path(request_path, index)
    with _turn(path):
        identity = {"id": review_id, "index": index, "file": file}
        held = _read_present(path) or {}
        body = {**identity, "notes": [], "draft": "", "status": None, "tour": [], **held, **identity}
        if change(body) is False:
            return body
        _write_whole(path, body)
        return _read_whole(path)


def save_page_notes(request_path, index, notes, bases, id_map, view=None, loaded=None, changed=None):
    """Merge the notes a page sends into the notes file. `bases` maps a page
    note id to the copy of that note the page last sent; `id_map` maps a page
    note id to the file's id for it and gains an entry when a note is renamed.
    With `view`, the name of the page load, the file holds that map (`page_ids`)
    and it is read and written with the notes; `loaded` is that of
    `_claim_note_ids`. The pages that give no name share one map, so an id in it
    counts for a note only while the words of the two agree. `changed` maps a
    page note id to the names of the fields the person changed on the page; a
    note it does not hold is new to the file."""
    _require(isinstance(notes, list), "notes is a list")
    _require(isinstance(bases, dict) and all(b is None or isinstance(b, dict) for b in bases.values()),
             "bases maps a note id to the note last sent")
    _require(isinstance(id_map, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in id_map.items()),
             "id_map maps a page note id to a file note id")
    sent = [n for n in notes if isinstance(n, dict) and isinstance(n.get("id"), str) and n["id"]]
    renamed = dict(id_map)

    def change(body):
        if view is not None:
            renamed.update(page_ids(body, view))
        if view == "":
            for note in sent:
                have = _note_in(body, renamed.get(note["id"]))
                if have is not None and _is_contradicted(have, note):
                    del renamed[note["id"]]
        claimed, claimed_bases = _claim_note_ids(renamed, sent, bases, body["notes"], loaded, _made_elsewhere(body, view))
        named = {ours["id"]: changed[note["id"]] for note, ours in zip(sent, claimed) if note["id"] in (changed or {})}
        body["notes"] = _merge_notes(body["notes"], claimed, claimed_bases, named)
        if view is not None:
            _keep_page_ids(body, view, renamed)

    body = _write_page(request_path, index, change)
    id_map.update(renamed)
    return body


def save_draft(request_path, index, note_id, text, view="", sent=(), loaded=None, clears=None):
    """Store what is typed and not yet sent on the note the page `view` calls
    `note_id` (`_name_note`), beside the drafts of the other notes. An empty text
    clears that note's draft; with `clears`, a list of texts, only one that is
    among them or that `view` wrote. `draft` and `draft_note` are cleared with the
    draft of the note they name."""
    _require(isinstance(note_id, str) and isinstance(text, str), "a draft is a note id and a text")
    page_id = note_id

    def change(body):
        note_id = _name_note(body, view, page_id, sent, loaded)
        drafts = body.get("drafts") if isinstance(body.get("drafts"), dict) else {}
        drafts = {k: v for k, v in drafts.items() if isinstance(k, str) and isinstance(v, str) and v}
        last_note, last_text = body.get("draft_note"), body.get("draft")
        if isinstance(last_note, str) and isinstance(last_text, str) and last_text and last_note not in drafts:
            drafts[last_note] = last_text
        by = body.get("drafts_by") if isinstance(body.get("drafts_by"), dict) else {}
        by = {k: v for k, v in by.items() if k in drafts and isinstance(v, str)}
        is_kept = (not text and clears is not None and note_id in drafts
                   and drafts[note_id] not in clears and by.get(note_id) != view)
        if text:
            drafts[note_id] = text
        elif not is_kept:
            drafts.pop(note_id, None)
        if not is_kept:
            by.pop(note_id, None)
        if text and view:
            by[note_id] = view
        body["drafts"] = drafts
        body.pop("drafts_by", None)
        if by:
            body["drafts_by"] = by
        if is_kept:
            return
        if text:
            body.update(draft=text, draft_note=note_id)
        elif not (body.get("draft_note") and body["draft_note"] != note_id):
            body["draft"] = ""
            body.pop("draft_note", None)

    return _write_page(request_path, index, change)


def mark_tour_seen(request_path, index, round, page=None):
    """Record the highest tour round the page has shown and, with `page`, the
    hash of the page file it was shown on."""
    _require(type(round) is int and round >= 1, "a tour round is a whole number from 1")
    _require(page is None or isinstance(page, str), "a page hash is text")

    def change(body):
        seen = body.get("tour_seen")
        seen = seen if type(seen) is int else 0
        body["tour_seen"] = max(seen, round)
        if round >= seen:
            if page:
                body["tour_seen_page"] = page
            else:
                body.pop("tour_seen_page", None)

    return _write_page(request_path, index, change)


def accept_move(request_path, index, note_id, card_id, view="", sent=(), loaded=None):
    """Anchor the note the page `view` calls `note_id` (`_name_note`) to the card
    `card_id`, as the human accepted on the page, and drop a proposal for that
    card."""
    _require(isinstance(card_id, str) and card_id != "", "a move names a card")

    def change(body):
        note = _note_in(body, _name_note(body, view, note_id, sent, loaded))
        if note is None:
            raise NotesError(f"no note {note_id!r} in the notes of this review")
        anchor = note.get("anchor")
        note["anchor"] = {**(anchor if isinstance(anchor, dict) else {}), "card_id": card_id}
        proposal = note.get("proposal")
        if isinstance(proposal, dict) and proposal.get("card_id") == card_id:
            del note["proposal"]

    return _write_page(request_path, index, change)


def page_answers(page_text):
    """`[(id, about)]` for each answer of a page, in page order: the fieldsets
    carrying `data-answer-id`, a card's own answer before its guesses."""
    found = []
    for tag in _FIELDSET_TAG.finditer(page_text):
        answer_id = _ANSWER_ID.search(tag.group(0))
        if answer_id is None or not answer_id.group(1).strip():
            continue
        about = _ANSWER_ABOUT.search(tag.group(0))
        found.append((html.unescape(answer_id.group(1)), html.unescape(about.group(1)) if about else ""))
    firsts = {}

    def rank(entry):
        guess = _GUESS_ANSWER.match(entry[0])
        card, number = (guess.group(1), int(guess.group(2))) if guess else (entry[0], 0)
        return firsts.setdefault(card, len(firsts)), number

    keys = [rank(entry) for entry in found]
    return [entry for _, entry in sorted(zip(keys, found), key=lambda pair: pair[0])]


def page_fields(page_text):
    """`{id: {"about", "choices"}}` for each answer of a page: the words
    answered and the values of its radio choices, in page order. A question, any
    answer but a marked guess's, also offers `other`."""
    fields = {}
    for tag in _FIELDSET_TAG.finditer(page_text):
        answer_id = _ANSWER_ID.search(tag.group(0))
        if answer_id is None or not answer_id.group(1).strip():
            continue
        about = _ANSWER_ABOUT.search(tag.group(0))
        end = page_text.find("</fieldset", tag.end())
        inside = page_text[tag.end(): end if end >= 0 else len(page_text)]
        values = [html.unescape(value.group(1)) for radio in _INPUT_TAG.finditer(inside)
                  if _INPUT_TYPE.search(radio.group(0)) and (value := _INPUT_VALUE.search(radio.group(0)))]
        name = html.unescape(answer_id.group(1))
        if not _GUESS_ANSWER.match(name) and OTHER_CHOICE not in values:
            values.append(OTHER_CHOICE)
        fields[name] = {"about": html.unescape(about.group(1)) if about else "", "choices": values}
    return fields


def _given(answer):
    """Whether a stored answer holds a choice or a text; the choice `other`
    counts only with the text that explains it."""
    if not isinstance(answer, dict):
        return False
    choice, text = answer.get("choice"), answer.get("text")
    written = isinstance(text, str) and text.strip() != ""
    if isinstance(choice, str) and choice.strip().lower() == OTHER_CHOICE:
        return written
    return (isinstance(choice, str) and choice.strip() not in ("", "-")) or written


def open_questions(compass_vault, request_path, request, positions, held=None):
    """`{position: [answer id]}` for the documents among `positions` whose
    `.html` page holds a question (a `data-answer-id` fieldset) with no answer
    in the document's notes file, in page order; a document with none is left
    out. An answer is given once it holds a choice or a text, `other` once it
    holds a text. Inside `deciding()` a page or a notes file that stays
    unreadable is a `FileUnreadable`. Elsewhere such a page has no question and
    such a notes file has no answer; the list `held` takes the path of each one
    that another process keeps from being read."""
    held = [] if held is None else held
    located = locate(compass_vault, request)
    if located is None:
        return {}
    found = {}
    for position in positions:
        rel, path = located[1][position]
        # A folder of that name is no page, now or later.
        if not rel.lower().endswith(".html") or os.path.isdir(path):
            continue
        page_text = _read_or_name(path, held, encoding="utf-8", errors="replace")
        if page_text is None:
            continue
        notes = notes_path(request_path, position)
        body = read_notes(notes) if _is_deciding() else _parse_object(_read_or_name(notes, held, encoding="utf-8-sig"))
        answers = body.get("answers") if isinstance(body, dict) else None
        answers = answers if isinstance(answers, dict) else {}
        ids = [answer_id for answer_id, _ in page_answers(page_text) if not _given(answers.get(answer_id))]
        if ids:
            found[position] = ids
    return found


def _read_or_name(path, held, **how):
    """The text of `path` read with `how`, None when it cannot be read. A file
    another process holds open is waited for inside `deciding()`,
    `FileUnreadable` when it stays held; elsewhere `held` takes its path."""
    def read():
        return Path(path).read_text(**how)

    try:
        return _when_released(read) if _is_deciding() else read()
    except PermissionError as error:
        if _is_deciding():
            raise _held_open(path) from error
        held.append(path)
    except (OSError, ValueError):
        pass
    return None


def open_questions_words(count):
    """The sentence that tells the human how many questions are open, in the
    words of the `approve_refused_open_questions` event of the state list;
    `question` stands for the one question."""
    event = next(e for e in _machine_of()["events"] if e["id"] == "approve_refused_open_questions")
    words = event["message"].replace("{n}", str(count))
    return words.replace("questions", "question") if count == 1 else words


def save_answer(request_path, index, answer_id, choice, text, about=""):
    """Store the human's answer `answer_id` whole in the notes file of the
    document at `index`: `{"choice", "text", "about", "at"}`. An empty choice is
    none. The other answers, the notes and the draft stay as they are."""
    _require(isinstance(answer_id, str) and answer_id.strip() != "", "an answer names its id")
    _require(isinstance(text, str), "an answer's text is a string")
    _require(choice is None or isinstance(choice, str), "an answer's choice is one word or null")
    choice = (choice or "").strip() or None
    _require(choice is None or len(choice.split()) == 1, "an answer's choice is one word or null")
    _require(isinstance(about, str), "about is the words of the question")
    stamp = datetime.now(timezone.utc).isoformat()

    def change(body):
        held = body.get("answers")
        answers = held if isinstance(held, dict) else {}
        answers[answer_id] = {"choice": choice, "text": text, "about": about, "at": stamp}
        body["answers"] = answers

    return _write_page(request_path, index, change)


def save_widget(request_path, index, record):
    """Store a widget's record whole in the notes file of the document at
    `index`, under `widgets` keyed by the JSON list `[type, id]`: `{"record", "at"}`. `record`
    is the data the widget's `save()` gave: a `type` and an `id`, each a
    non-blank string, and its other fields as JSON. A later record of the same
    type and id replaces the earlier one; the notes, answers and draft stay as
    they are."""
    _require(isinstance(record, dict), "a widget record is an object")
    for name in ("type", "id"):
        _require(isinstance(record.get(name), str) and record[name].strip() != "", f"a widget record names its {name}")
    try:
        json.dumps(record)
    except (TypeError, ValueError):
        raise NotesError("a widget record is JSON data")
    key = json.dumps([record["type"], record["id"]], ensure_ascii=False, separators=(",", ":"))
    stamp = datetime.now(timezone.utc).isoformat()

    def change(body):
        held = body.get("widgets")
        widgets = held if isinstance(held, dict) else {}
        old = widgets.get(f"{record['type']}:{record['id']}")
        if isinstance(old, dict) and isinstance(old.get("record"), dict) and (
                old["record"].get("type"), old["record"].get("id")) == (record["type"], record["id"]):
            del widgets[f"{record['type']}:{record['id']}"]
        widgets[key] = {"record": record, "at": stamp}
        body["widgets"] = widgets

    return _write_page(request_path, index, change)


def held_widgets(body):
    """The widget records a notes body holds, oldest first: the `record` of
    each entry of `widgets`. A body with no `widgets` holds none."""
    held = body.get("widgets") if isinstance(body, dict) else None
    if not isinstance(held, dict):
        return []
    entries = [e for e in held.values() if isinstance(e, dict) and isinstance(e.get("record"), dict)]
    return [e["record"] for e in sorted(entries, key=lambda e: str(e.get("at", "")))]


def _held_answers(body):
    """`{id: {"choice", "text"}}` for the answers of a notes body that are
    whole, in file order."""
    held = body.get("answers") if isinstance(body, dict) else None
    out = {}
    for answer_id, answer in (held.items() if isinstance(held, dict) else []):
        if not (isinstance(answer, dict) and isinstance(answer.get("text"), str)):
            continue
        choice = answer.get("choice")
        if choice is not None and not (isinstance(choice, str) and len(choice.split()) == 1):
            continue
        out[answer_id] = {"choice": choice, "text": answer["text"]}
    return out


def held_answers(body, page_text=None):
    """`[(id, {"choice", "text"})]` of a notes body in page order. With a page
    text only the answers the page holds are listed, the others staying in the
    notes file; with none, every whole answer in file order."""
    held = _held_answers(body)
    if not page_text:
        return list(held.items())
    return [(answer_id, held[answer_id]) for answer_id, _ in page_answers(page_text) if answer_id in held]


def answer_line(answer_id, answer):
    """`<id> <choice> <text>`: the choice one word or `-`, the text a JSON
    string."""
    id_word = re.sub(r"\s", "_", answer_id)
    return f"{id_word} {answer.get('choice') or '-'} {json.dumps(answer['text'])}"


def changed_answers(body, page_text=None):
    """`(answers, changed)`: every answer of the notes body in page order and
    those whose choice or text differs from what `sent_answers` holds."""
    answers = held_answers(body, page_text)
    sent = body.get("sent_answers") if isinstance(body.get("sent_answers"), dict) else {}
    return answers, [(i, a) for i, a in answers if sent.get(i) != a]


def mark_answers_sent(path, printed):
    """Record in `sent_answers` of the notes file at `path` the answers a send
    printed, `[(id, {"choice", "text"})]`."""
    def change(body):
        held = body.get("sent_answers")
        snapshot = held if isinstance(held, dict) else {}
        snapshot.update({answer_id: dict(answer) for answer_id, answer in printed})
        body["sent_answers"] = snapshot

    _change_notes(path, change)


def _holds_words(have, note):
    """Whether the file's note `have` is there and holds every message of the
    page's copy `note`, when it has one; one the file's note names in `removed`
    counts as held."""
    if have is None or note is None:
        return have is not None
    held = {_message_key(m) for m in [*_messages_of(have), *_removed_of(have)] if isinstance(m, dict)}
    return all(_message_key(m) in held for m in _messages_of(note) if isinstance(m, dict))


def write_send(request_path, index, note_ids, at=None, view="", sent=(), loaded=None):
    """Write the next `<id>.send.<n>.json` once the notes file holds every note
    of `note_ids`, the ids of the page `view`, with every message of its copy in
    `sent`, and return its body. A note made on the page has its id in
    `page_ids`, so one that is neither there nor in `loaded` is not saved. `at`
    is kept when it is an ISO time."""
    _require(isinstance(note_ids, list) and all(isinstance(i, str) for i in note_ids),
             "a send names a list of note ids")
    review_id, file = _listed_document(request_path, index)
    notes = notes_path(request_path, index)
    prefix = Path(request_path).name.replace(".request.json", ".send")
    sends = Path(request_path).with_name(prefix)
    with _turn(notes):
        held = _read_present(notes) or {"notes": []}
        said = {n["id"]: n for n in sent}
        ids = page_ids(held, view)
        unsaved = [i for i in note_ids if (loaded is not None and i not in ids and i not in loaded)
                   or not _holds_words(_note_in(held, ids.get(i, i)), said.get(i))]
        if unsaved:
            raise NotesError(f"not sent, the notes file does not hold {', '.join(map(repr, unsaved))}")
        with _turn(sends):
            taken = [int(found.group(1)) for found in
                     (_SEND_NAME.search(p.name) for p in sends.parent.glob(glob.escape(prefix) + ".*.json"))
                     if found]
            number = max(taken, default=0) + 1
            stamp = at if _moment(at) else datetime.now(timezone.utc).isoformat()
            while True:
                target = sends.with_name(f"{prefix}.{number}.json")
                try:
                    _write_new(target, {"id": review_id, "n": number, "index": index, "file": file, "at": stamp})
                    break
                except FileExistsError:
                    number += 1
            with deciding():
                body = read_json(target)
            if body is None:
                raise NotesError(f"{target.name} is not whole")
            return body


class AnswerRefused(Exception):
    """An answer the review does not take. `reason` is `closed` (the review is
    closed), `settled` (the document already holds this verdict, or a newer
    review holds the document), `working` (Compass is answering a send) or
    `invalid`; the message says why."""

    def __init__(self, reason, text):
        super().__init__(text)
        self.reason = reason


def unit_positions(request, position):
    """The positions answered together with `position`, by position: its own,
    and those of the `.html` page of the same folder and name when it is a
    `.md` record, or of the record when it is the page."""
    names = request_files(request)
    stem, extension = posixpath.splitext(names[position])
    partner = {".md": ".html", ".html": ".md"}.get(extension.lower())
    found = [position]
    if partner:
        found += [i for i, name in enumerate(names)
                  if i != position and posixpath.splitext(name)[0] == stem
                  and posixpath.splitext(name)[1].lower() == partner]
    return sorted(found)


def _next_revision(request_path, index):
    """One past the highest revision number any `<id>.revision.<index>.<k>.json`
    beside the request holds, valid or not."""
    prefix = Path(request_path).name.replace(".request.json", ".revision.")
    numbers = []
    for path in Path(request_path).parent.glob(glob.escape(prefix) + "*.json"):
        named = _REVISION_NAME.search(path.name)
        if named and int(named.group(1)) == index and path.name[: -len(named.group(0))] + ".revision." == prefix:
            numbers.append(int(named.group(2)))
    return max(numbers, default=0) + 1


def _answer_body(request, names, positions, word, note, stamp, whole):
    """The JSON body of an answer file for `positions`, in the shape the
    review add-ons write: `comments` and `edited` always, `files` only when
    the review lists several documents, and then a trimmed `note` on each entry
    that has one, the top-level `notes` holding one `<name>: <note>` line per
    noted entry. A whole answer (`<id>.verdict.json`) to a one-document review
    keeps the note as `notes`; a partial answer or revision lists its entries
    with their `index`."""
    if whole and len(names) == 1:
        return {"id": request["id"], "file": names[0], "verdict": word, "notes": note, "comments": [],
                "edited": [], "at": stamp}
    items = []
    for i in positions:
        item = {"file": names[i], "read": True, "verdict": word}
        if not whole:
            item["index"] = i
        if note.strip():
            item["note"] = note.strip()
        items.append(item)
    lines = [f"{posixpath.basename(item['file'])}: {item['note']}" for item in items if "note" in item]
    return {"id": request["id"], "file": items[0]["file"], "verdict": word, "notes": "\n".join(lines),
            "comments": [], "edited": [], "files": items, "at": stamp}


def answer_document(request_path, request, position, word, note=""):
    """Write the human's answer `word` (`approved` or `changes`) with `note`
    for the document at `position`, and for the other half of its record and
    page pair. Positions with no answer get one: `<id>.verdict.json` when the
    answer covers every listed document and nothing was answered before, else
    `<id>.verdict.<n>.json`. Positions whose current verdict is the other word
    get the next `<id>.revision.<i>.<k>.json`. Returns the positions written.
    Raises `AnswerRefused` when the review is a page to read (reason
    `read_only`), when the review is closed, when a newer review holds
    the document, or when every position already holds `word`, and
    `NotesError` when the note cannot be stored. The decision and the writes
    are one step under the review's answer lock."""
    names = request_files(request)
    if word not in VERDICTS or type(position) is not int or not 0 <= position < len(names):
        raise AnswerRefused("invalid", "the answer names a verdict word and a listed document")
    if is_read_only(request):
        raise AnswerRefused("read_only", READ_ONLY_REFUSAL)
    turn = Path(request_path).with_name(Path(request_path).name.replace(".request.json", ".answer"))
    with _turn(turn):
        if is_closed(request_path, request):
            raise AnswerRefused("closed", "the review is closed")
        wanted = unit_positions(request, position)
        if set(wanted) & moved_indexes(request_path, request):
            raise AnswerRefused("settled", "a newer review holds this document")
        answered = answer_verdicts(request_path, request)
        current = current_verdicts(request_path, request)
        fresh = [i for i in wanted if i not in answered]
        changed = [i for i in wanted if i in answered and current[i] != word]
        if not fresh and not changed:
            raise AnswerRefused("settled", f"the document already holds the verdict {word}")
        if changed and _later_listing(request_path, request, set(changed)):
            raise AnswerRefused("settled", "a newer review lists this document")
        stamp = datetime.now(timezone.utc).isoformat()

        try:
            if fresh:
                whole = not answered and len(fresh) == len(names)
                target = (verdict_path(request_path) if whole else Path(request_path).with_name(
                    Path(request_path).name.replace(".request.json", f".verdict.{min(fresh)}.json")))
                _write_new(target, _answer_body(request, names, fresh, word, note, stamp, whole))
            for i in changed:
                number = _next_revision(request_path, i)
                body = _answer_body(request, names, [i], word, note, stamp, False)
                if len(names) == 1:
                    body["notes"] = body["files"][0].get("note", "")
                while True:
                    try:
                        _write_new(revision_path(request_path, i, number), {**body, "revision": number})
                        break
                    except FileExistsError:
                        number += 1
        except FileExistsError:
            raise AnswerRefused("settled", "the document was answered while this answer was written")
        return sorted(fresh + changed)


@contextlib.contextmanager
def while_open(request_path):
    """Hold the review's answer lock for the block, so a write made inside it
    and `finish` never interleave: raises `AnswerRefused` with reason `closed`
    when the review has ended (see `has_ended`) and with reason `read_only` when
    it is a page to read, and writes nothing."""
    turn = Path(request_path).with_name(Path(request_path).name.replace(".request.json", ".answer"))
    with _turn(turn):
        if has_ended(request_path):
            raise AnswerRefused("closed", "the review is closed")
        if is_read_only(read_json(request_path)):
            raise AnswerRefused("read_only", READ_ONLY_REFUSAL)
        yield


# The state list ships in the review plugin folder of whichever host carries it; the one
# `machine.js` under `plugin/*/compass-review/` is the table every part reads.
MACHINE_FILE = next(iter(sorted(Path(__file__).resolve().parents[1].glob("*/compass-review/machine.js"))),
                    Path(__file__).resolve().parent / "machine.js")
_MACHINE_JSON = re.compile(r"// MACHINE begin\s*const MACHINE = (.*?);\s*// MACHINE end", re.DOTALL)


class MachineError(ValueError):
    """The review state list cannot be used: its file is missing or unreadable,
    holds no marked table, or the table names something it does not define."""


def find_machine_problems(machine):
    """The broken references, missing refusal reasons and repeated looks or
    messages of a state table, as a list of sentences; empty when it is sound.
    The same checks run in `machine.js`, so a table is judged alike by the
    service and by the pages."""
    if not isinstance(machine, dict):
        return ["the state list is not an object"]
    found = []
    parts = machine.get("parts") or {}
    states = machine.get("states") or []
    events = machine.get("events") or []
    looks = machine.get("looks") or {}
    actions = machine.get("actions") or {}
    by_key = {}
    for state in states:
        key = f"{state.get('part')}.{state.get('id')}"
        if state.get("part") not in parts:
            found.append(f"state {state.get('id')} names unknown part {state.get('part')}")
        if key in by_key:
            found.append(f"state {key} is listed twice")
        by_key[key] = state
    for part_id, part in parts.items():
        if f"{part_id}.{part.get('initial')}" not in by_key:
            found.append(f"part {part_id} starts in unknown state {part.get('initial')}")
        for state_id in part.get("states") or []:
            if f"{part_id}.{state_id}" not in by_key:
                found.append(f"part {part_id} lists unknown state {state_id}")
    for event in events:
        part_id = event.get("part")
        if part_id not in parts:
            found.append(f"event {event.get('id')} names unknown part {part_id}")
        for origin in event.get("from") or []:
            if f"{part_id}.{origin}" not in by_key:
                found.append(f"event {event.get('id')} starts from unknown state {origin}")
        target = event.get("to")
        if target != "=" and f"{part_id}.{target}" not in by_key:
            found.append(f"event {event.get('id')} ends in unknown state {target}")
        if event.get("look") not in looks:
            found.append(f"event {event.get('id')} names unknown look {event.get('look')}")
        if not isinstance(event.get("message"), str) or not event.get("message"):
            found.append(f"event {event.get('id')} has no message")
    for state in states:
        key = f"{state.get('part')}.{state.get('id')}"
        if state.get("look") not in looks:
            found.append(f"state {key} names unknown look {state.get('look')}")
        if not isinstance(state.get("message"), str) or not state.get("message"):
            found.append(f"state {key} has no message")
        for part_id, names in (state.get("only_with") or {}).items():
            if part_id not in parts:
                found.append(f"state {key} names unknown part {part_id}")
            for name in names:
                if f"{part_id}.{name}" not in by_key:
                    found.append(f"state {key} names unknown state {name}")
        for action in state.get("allows") or []:
            if action not in actions:
                found.append(f"state {key} allows unknown action {action}")
    for action_id, action in actions.items():
        for part_id in action.get("parts") or []:
            if part_id not in parts:
                found.append(f"action {action_id} names unknown part {part_id}")
                continue
            for state in (s for s in states if s.get("part") == part_id):
                if action_id in (state.get("allows") or []):
                    continue
                reason = (state.get("refusals") or {}).get(action_id) or state.get("refusal")
                if not isinstance(reason, str) or not reason:
                    found.append(f"state {part_id}.{state.get('id')} refuses {action_id} with no reason")
    priority = machine.get("priority") or []
    seen = set()
    for key in priority:
        if key not in by_key:
            found.append(f"priority names unknown state {key}")
        if key in seen:
            found.append(f"priority lists {key} twice")
        seen.add(key)
    loud = [f"{s.get('part')}.{s.get('id')}" for s in states
            if (parts.get(s.get("part")) or {}).get("picker") and not s.get("quiet")]
    found += [f"priority leaves out state {key}" for key in loud if key not in seen]
    found += [f"priority lists quiet state {key}" for key in priority if key in by_key and key not in loud]
    rest = machine.get("rest")
    if rest not in by_key:
        found.append(f"rest names unknown state {rest}")
    elif not priority or priority[-1] != rest:
        found.append(f"rest {rest} is not the last of the priority")
    owners = [(f"{s.get('part')}.{s.get('id')}", s) for s in states] + [(f"event {e.get('id')}", e) for e in events]
    for field, quote in (("look", ""), ("message", '"')):
        users = {}
        for owner, item in owners:
            value = item.get(field)
            if value in users:
                found.append(f"{field} {quote}{value}{quote} is used by {users[value]} and {owner}")
            users[value] = owner
    return found


def load_machine(path=None):
    """The review state list held in `machine.js` (or the file at `path`): the
    JSON between its MACHINE markers, as one dict. Raises `MachineError` naming
    what is wrong when the file is missing, holds no table or holds a table that
    refers to a state, look or action it does not define."""
    source = Path(path) if path is not None else MACHINE_FILE
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as error:
        raise MachineError(f"the review state list {source.name} cannot be read: {error}") from error
    marked = _MACHINE_JSON.search(text)
    if marked is None:
        raise MachineError(f"{source.name} holds no table between its MACHINE markers")
    try:
        machine = json.loads(marked.group(1))
    except ValueError as error:
        raise MachineError(f"the table in {source.name} is not valid JSON: {error}") from error
    try:
        found = find_machine_problems(machine)
    except (AttributeError, TypeError) as error:
        raise MachineError(f"the table in {source.name} has the wrong shape: {error}") from error
    if found:
        raise MachineError(f"the table in {source.name} is not sound: " + "; ".join(found))
    return machine


# The states of the parts a review's files hold, as the table of `machine.js` names them.
ENDED_LIFECYCLES = ("closed", "withdrawn", "replaced")
WORKING_SENDS = ("saved_waiting", "taken", "working", "stranded")
OPEN_ROUND_SENDS = ("taken", "working")
FILE_PARTS = ("lifecycle", "send", "answer", "verdict", "next")
LIVE_PARTS = ("agent", "connection", "page", "tab")


def _lifecycle(request_path, request, now, exact):
    """The lifecycle state of a review read from its files: `withdrawn` when
    the request file is gone (a request file that cannot be read yet is read as
    `open`); `replaced` when newer reviews hold every one of its documents
    and the review is closed or answered and revisable; `closed` on the
    `<id>.closed` marker, an answer to a request that is not revisable, or
    `REVISE_SECONDS` after the newest answer once every answer and send is
    taken; `all_answered`, `part_answered`,
    `open` (its `<id>.seen` exists) or `requested` otherwise. With `exact` False
    a closed marker is `closed` without looking for a later request, so a
    caller that asks only whether the review ended reads fewer files."""
    if not Path(request_path).exists():
        return "withdrawn"
    marker = closed_path(request_path).exists()
    if marker and not exact:
        return "closed"
    if request is None:
        return "closed" if marker else ("open" if seen_path(request_path).exists() else "requested")
    answered = is_answered(request_path, request)
    timed_out = False
    if answered and is_revisable(request):
        newest = _window_start(request_path, request)
        timed_out = (newest is not None and (time.time() if now is None else now) - newest >= REVISE_SECONDS
                     and not holds_untaken(request_path, request))
        if timed_out and not exact:
            return "closed"
    if marker or (answered and is_revisable(request)):
        if _is_replaced(request_path, request):
            return "replaced"
        if marker or timed_out:
            return "closed"
    if answered:
        return "all_answered" if is_revisable(request) else "closed"
    if answered_indexes(request_path, request):
        return "part_answered"
    return "open" if seen_path(request_path).exists() else "requested"


def _statuses(request_path):
    """`[(path, status)]` for each notes file of the review that holds a status
    object, and for `<id>.progress.json` when it is whole."""
    found = []
    for _, path in notes_files(request_path):
        body = read_notes(path)
        status = body.get("status") if body else None
        if isinstance(status, dict):
            found.append((path, status))
    progress = progress_path(request_path)
    status = read_json(progress)
    if isinstance(status, dict):
        found.append((progress, status))
    return found


def _status_follows_send(request_path, path, status, wanted, number, taken):
    """Whether `status`, read from the notes file `path`, has the state
    `wanted` and was written after send `number` was handed on: its
    `after_send` is `number` or more; a status without one counts only when the
    send was handed on (`taken`) and the file is no older than its marker."""
    if status.get("state") != wanted:
        return False
    seen = status.get("after_send")
    if isinstance(seen, int) and not isinstance(seen, bool):
        return seen >= number
    if not taken:
        return False
    try:
        marker = next(marker_of(p) for n, p, _ in send_files(request_path) if n == number)
        return Path(path).stat().st_mtime_ns >= marker.stat().st_mtime_ns
    except (OSError, StopIteration):
        return True


# The send state each judged state reads as.
JUDGED_SENDS = {"working": "working", "taken": "taken", "done": "done", "stopped": "stopped",
                "session_gone": "stopped", "handed_off": "handed_off", "unheard": "saved_unheard",
                "rest": "idle"}


def _send_state(request_path, lifecycle, now=None):
    """The send state of a review: what `judge` says while the review is not
    over, else what the send files say (`_round_state`). A review with no send
    holds Compass's work on an answer in its answer part, so its send part is
    `idle` unless Compass stopped, waits on another review or nothing can take
    the answer."""
    state = _round_state(request_path, lifecycle)
    if lifecycle in ENDED_LIFECYCLES:
        return state
    request = read_json(request_path)
    if request is None or is_read_only(request):
        return state
    judged = judge(gather_facts(request_path, request, now)[0])[0]
    if judged is None:
        return state
    if judged == "session_gone" and state == "saved_waiting":
        return "saved_unheard"
    if state == "idle" and judged in ("working", "taken", "done", "rest"):
        return state
    return JUDGED_SENDS[judged]


def _round_state(request_path, lifecycle):
    """The state of the send round read from the files: `idle` with no send;
    `working` or `taken` while a send handed on has no `done` status after it (a
    `working` status after it makes it `working`); `saved_waiting` for a send
    nobody has handed on that no `done` status answers; `stranded` for either
    once the review has ended; `done` when the newest send is answered."""
    sends = send_files(request_path)
    if sends and lifecycle not in ENDED_LIFECYCLES:
        request = read_json(request_path)
        if request is not None:
            gone = taken_over_positions(request_path, request)
            sends = [sent for sent in sends if sent[2]["index"] not in gone]
    if not sends:
        return "idle"
    newest = sends[-1][0]
    taken = {n for n, path, _ in sends if marker_of(path).exists()}
    handed = max(taken, default=0)
    statuses = _statuses(request_path)

    def after(wanted, number):
        return any(_status_follows_send(request_path, path, status, wanted, number, number in taken)
                   for path, status in statuses)

    round_open = handed > 0 and not after("done", handed)
    works = not after("done", newest)
    if lifecycle in ENDED_LIFECYCLES:
        return "stranded" if works or round_open else "done"
    if round_open:
        return "working" if after("working", handed) else "taken"
    return "saved_waiting" if works else "done"


def answer_count(request_path, request):
    """How many answer and revision files the review holds."""
    return len(_answer_files(request_path, request))


def _taken_answers(request_path, request):
    """How many answer and revision files of the review a waiter handed on."""
    return sum(1 for path in _answer_files(request_path, request) if marker_of(path).exists())


def _count_answers_done(status):
    """How many answer files a `done` status of the review has covered: the
    `after_answers` of a `done` status, the `answers_done` a later `working`
    status keeps from it, else None."""
    count = status.get("after_answers" if status.get("state") == "done" else "answers_done")
    return count if isinstance(count, int) and not isinstance(count, bool) else None


def _status_covers_answers(path, status, total, newest_marker):
    """Whether the `done` status read from `path` was written after every one of
    the `total` answer files was handed on: its `after_answers` is `total` or
    more; a status without the field counts when its file is no older than the
    newest marker. A `working` status covers the answers its `answers_done`
    counts."""
    seen = _count_answers_done(status)
    if seen is not None:
        return seen >= total
    if status.get("state") != "done":
        return False
    try:
        return Path(path).stat().st_mtime_ns >= newest_marker
    except OSError:
        return False


def _answer_state(request_path, request, lifecycle):
    """The answer state of a review read from its files: `idle` with no answer
    file, once the review has ended, or once a `done` status covers every
    answer; `saved_waiting` while an answer or revision file has no `.taken`
    marker; `taken` when every one has its marker and no `done` status covers
    them."""
    if request is None or lifecycle in ENDED_LIFECYCLES:
        return "idle"
    files = _answer_files(request_path, request)
    if not files:
        return "idle"
    markers = [marker_of(path) for path in files]
    if not all(marker.exists() for marker in markers):
        return "saved_waiting"
    try:
        newest = max(marker.stat().st_mtime_ns for marker in markers)
    except OSError:
        return "taken"
    covered = any(_status_covers_answers(path, status, len(files), newest) for path, status in _statuses(request_path))
    return "idle" if covered else "taken"


def _verdict_states(request_path, request):
    """`[{"index", "file", "state", "moved"}]`, one per listed document: its
    current verdict as `unanswered`, `approved` or `changes`; `moved` is True
    for a document a newer review took over while this one still holds another,
    or one marked `<id>.moved.<i>`. A page to read has no entry."""
    if is_read_only(request):
        return []
    current = current_verdicts(request_path, request)
    moved = moved_indexes(request_path, request)
    if not _is_replaced(request_path, request):
        moved = taken_over_positions(request_path, request)
    return [{"index": i, "file": name, "state": current.get(i, "unanswered"), "moved": i in moved}
            for i, name in enumerate(request_files(request))]


def _next_state(request_path, request):
    """`no_next`, `preparing` or `next_ready`: what `next_version` finds."""
    following = next_version(request_path, request)
    if following is None:
        return "no_next"
    return "preparing" if following["id"] is None else "next_ready"


_MACHINE_HELD = {}


def _machine_of(path=None):
    """`load_machine()` once per version of the file."""
    source = Path(path) if path is not None else MACHINE_FILE
    try:
        stamp = source.stat().st_mtime_ns
    except OSError:
        stamp = None
    held = _MACHINE_HELD.get(source)
    if held is None or held[0] != stamp:
        held = _MACHINE_HELD[source] = (stamp, load_machine(source))
    return held[1]


def _refusal(machine, state, action):
    """The reason state `state` of the table refuses `action`."""
    return ((state.get("refusals") or {}).get(action) or state.get("refusal")
            or f"{machine['actions'][action]['label']} is not allowed now.")


def _actions(machine, parts):
    """`(allowed, refused, undecided)` for the actions of the table, from the
    states of the parts the files hold. An action is allowed when every file part
    that governs it allows it; for the verdict part, when a document that no newer
    review holds allows it. `refused` maps an action to the reason of the first
    part that refuses it. An action only live parts govern is `undecided`."""
    by_key = {f"{s['part']}.{s['id']}": s for s in machine["states"]}
    allowed, refused, undecided = [], {}, []
    for action, spec in machine["actions"].items():
        governed = [part for part in spec["parts"] if part in FILE_PARTS]
        if not governed:
            undecided.append(action)
            continue
        reason = None
        for part in governed:
            states = parts[part]
            if part == "verdict":
                states = [d["state"] for d in states if not d["moved"]]
                options = [by_key[f"verdict.{state}"] for state in states]
                if options and not any(action in o["allows"] for o in options):
                    reason = _refusal(machine, options[0], action)
                continue
            state = by_key[f"{part}.{states}"]
            if action not in state["allows"]:
                reason = _refusal(machine, state, action)
            if reason:
                break
        if reason:
            refused[action] = reason
        else:
            allowed.append(action)
    return allowed, refused, undecided


def review_state(request_path, request=None, now=None, only=None, exact=True):
    """The state of the review whose request file is `request_path`, read from
    the files beside it: `{"id", "parts", "live"}` and, when every file part is
    read, `"allowed"`, `"refused"` and `"undecided"`.

    `parts` maps `lifecycle`, `send`, `answer` and `next` to a state of the table in
    `machine.js` and `verdict` to one `{"index", "file", "state", "moved"}` per
    listed document. `live` maps each part only a running service, page or agent
    holds (`agent`, `connection`, `page`, `tab`) to `unknown`. `allowed` lists
    the actions the file parts allow, in the table's order; `refused` maps each
    action a file part refuses to its reason; `undecided` lists the actions only
    live parts decide. `only` names the file parts to read, and a reading of
    some of them holds no actions. `request` is the request body when the caller
    has it, `now` a time in seconds. With `exact` False a review closed by its
    marker reads `closed` even when a newer review replaced it."""
    request_path = Path(request_path)
    if request is None:
        request = read_json(request_path)
    wanted = FILE_PARTS if only is None else tuple(only)
    lifecycle = _lifecycle(request_path, request, now, exact)
    parts = {}
    for name in wanted:
        if name == "lifecycle":
            parts[name] = lifecycle
        elif name == "send":
            parts[name] = _send_state(request_path, lifecycle, now)
        elif name == "answer":
            parts[name] = _answer_state(request_path, request, lifecycle)
        elif name == "verdict":
            parts[name] = _verdict_states(request_path, request) if request is not None else []
        elif name == "next":
            parts[name] = _next_state(request_path, request) if request is not None else "no_next"
        else:
            raise ValueError(f"{name!r} is not a part the files hold")
    state = {"id": request_path.name[: -len(".request.json")], "parts": parts,
             "live": {name: "unknown" for name in LIVE_PARTS}}
    if only is None:
        allowed, refused, undecided = _actions(_machine_of(), parts)
        if is_read_only(request):
            refused = {action: READ_ONLY_REFUSAL for action in [*allowed, *refused]}
            allowed = []
            state["read_only"] = True
        state.update(allowed=allowed, refused=refused, undecided=undecided)
    return state


def has_ended(request_path, request=None, now=None):
    """Whether the review is over: its lifecycle is one of `ENDED_LIFECYCLES`."""
    state = review_state(request_path, request, now, only=("lifecycle",), exact=False)
    return state["parts"]["lifecycle"] in ENDED_LIFECYCLES


def compass_works(request_path):
    """Whether Compass has a send to answer: the send part of `review_state`
    is one of `WORKING_SENDS`: a send exists, handed on by a waiter or not, and
    no notes file of the review reports `done` after it. A send that reads
    `stopped`, `handed_off` or `saved_unheard` leaves the human free."""
    return review_state(request_path, only=("send",), exact=False)["parts"]["send"] in WORKING_SENDS


def finish(request_path):
    """Approve every listed document whose current verdict is not `approved`,
    then write `<id>.closed`: the human is done. A document with no answer gets
    the answer `answer_document` writes (`<id>.verdict.json` when it covers the
    whole review and nothing was answered before, else
    `<id>.verdict.<n>.json`); a document whose current verdict is `changes`
    gets the next `<id>.revision.<i>.<k>.json`; a document already approved
    gets no file, and a document a newer review took over (`<id>.moved.<i>`) or
    lists, as `answer_document` also holds, is left as it is. The
    decision, the writes and the marker are one step under the review's answer
    lock. Returns the sorted positions an answer or revision was written for.
    Raises `AnswerRefused` and writes nothing when the review is a page to read
    (reason `read_only`), is closed (reason `closed`) or Compass works on a send
    (reason `working`; see `compass_works`)."""
    request = read_json(request_path)
    if is_read_only(request):
        raise AnswerRefused("read_only", READ_ONLY_REFUSAL)
    turn = Path(request_path).with_name(Path(request_path).name.replace(".request.json", ".answer"))
    with _turn(turn):
        if request is None or is_closed(request_path, request):
            raise AnswerRefused("closed", "the review is closed")
        if compass_works(request_path):
            raise AnswerRefused("working", "Compass is still answering a send")
        names = request_files(request)
        moved = moved_indexes(request_path, request)
        answered = answer_verdicts(request_path, request)
        current = current_verdicts(request_path, request)
        fresh = [i for i in range(len(names)) if i not in answered and i not in moved]
        changed = [i for i in sorted(answered)
                   if current[i] != "approved" and not _later_listing(request_path, request, {i})]
        stamp = datetime.now(timezone.utc).isoformat()
        try:
            if fresh:
                whole = not answered and len(fresh) == len(names)
                target = (verdict_path(request_path) if whole else Path(request_path).with_name(
                    Path(request_path).name.replace(".request.json", f".verdict.{min(fresh)}.json")))
                _write_new(target, _answer_body(request, names, fresh, "approved", "", stamp, whole))
            for i in changed:
                number = _next_revision(request_path, i)
                body = _answer_body(request, names, [i], "approved", "", stamp, False)
                if len(names) == 1:
                    body["notes"] = body["files"][0].get("note", "")
                while True:
                    try:
                        _write_new(revision_path(request_path, i, number), {**body, "revision": number})
                        break
                    except FileExistsError:
                        number += 1
        except FileExistsError:
            raise AnswerRefused("closed", "the review was answered while it was finished")
        closed_path(request_path).write_bytes(b"")
        return sorted(fresh + changed)


_SLIDE_OR_CARD = re.compile(r"""<[a-zA-Z][^>]*?\sdata-(slide|card)-id\s*=\s*(?:"([^"]*)"|'([^']*)')""")


def page_slides(page_text):
    """The slides of a page as the note layer measures them, in document order:
    `[{"id", "cards"}]`, one per element holding `data-slide-id`, `cards` being
    the `data-card-id` values that follow it before the next slide."""
    slides = []
    for found in _SLIDE_OR_CARD.finditer(page_text or ""):
        value = html.unescape(found.group(2) if found.group(2) is not None else found.group(3))
        if found.group(1) == "slide":
            slides.append({"id": value, "cards": []})
        elif slides:
            slides[-1]["cards"].append(value)
    return slides


def _spot(anchor):
    """The `spot` `{"y", "x"}` of an anchor when both are numbers, else None."""
    spot = anchor.get("spot")
    if not isinstance(spot, dict):
        return None
    y, x = spot.get("y"), spot.get("x")
    numbers = all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in (y, x))
    return (y, x) if numbers else None


def notes_in_page_order(notes, page_text=""):
    """`notes` in the order the review page shows them (the note layer's
    `notesInPageOrder` and `compareOrderKeys`): by the index of the note's
    slide among `page_slides` (the slide its anchor's `slide_id` names, else the
    first holding its `card_id`; a note on no slide of the page last), then the
    top and then the left of `anchor.spot`, the mark's place on its slide that
    the page writes (a note with no spot after those with one on its slide),
    then the file's order. Notes on no slide come last, in the file's order."""
    slides = page_slides(page_text)
    infinity = float("inf")

    def slide_of(anchor):
        named = anchor.get("slide_id")
        if isinstance(named, str) and named:
            for at, slide in enumerate(slides):
                if slide["id"] == named:
                    return at
        card = anchor.get("card_id")
        if isinstance(card, str) and card:
            for at, slide in enumerate(slides):
                if card in slide["cards"]:
                    return at
        return infinity

    def place(item):
        position, note = item
        anchor = note.get("anchor") if isinstance(note, dict) and isinstance(note.get("anchor"), dict) else {}
        slide = slide_of(anchor)
        spot = (_spot(anchor) if slide != infinity else None) or (infinity, infinity)
        return (slide, spot[0], spot[1], position)
    return [note for _, note in sorted(enumerate(notes), key=place)]


CONFIDENCES = ("sure", "maybe", "guess")
VERDICT_KINDS = ("good", "bad", "research")


def note_confidence(note):
    """The confidence of a verdict note: its `confidence` field, or, for a note
    written with no such field, its latest human message that is a confidence
    word. None when it has none."""
    if not isinstance(note, dict):
        return None
    if "confidence" in note:
        return note["confidence"] if note["confidence"] in CONFIDENCES else None
    if note.get("kind") not in VERDICT_KINDS:
        return None
    words = [m["text"].strip().lower() for m in _messages_of(note)
             if isinstance(m, dict) and m.get("author") == "human" and isinstance(m.get("text"), str)
             and m["text"].strip().lower() in CONFIDENCES]
    return words[-1] if words else None


def is_open_note(note):
    """Whether a note waits on Compass: neither resolved nor deleted, it has a
    message, and its last message is the human's or its `confidence_at` is
    later than that message."""
    messages = note.get("messages") if isinstance(note, dict) else None
    if not (isinstance(note, dict) and not note.get("resolved") and not note.get("deleted")
            and bool(messages) and isinstance(messages[-1], dict)):
        return False
    if messages[-1].get("author") == "human":
        return True
    changed, last = _moment(note.get("confidence_at")), _moment(messages[-1].get("at"))
    return changed is not None and last is not None and changed > last


def shown_notes(body):
    """The notes of a notes file that are not deleted, in file order."""
    return [n for n in body["notes"] if isinstance(n, dict) and not n.get("deleted")]


def send_files(request_path):
    """`[(n, path, body)]` for each whole `<id>.send.<n>.json` beside the
    request file, by `n` ascending. A send that is not yet whole, or whose
    `n` or `index` is not an integer, is left out."""
    prefix = Path(request_path).name.replace(".request.json", ".send.")
    found = []
    for path in _beside(Path(request_path).parent, prefix, ".json"):
        named = _SEND_NAME.search(path.name)
        if not named or path.name[: -len(named.group(0))] + ".send." != prefix:
            continue
        body = read_json(path)
        if body is not None and all(isinstance(body.get(k), int) and not isinstance(body.get(k), bool)
                                    for k in ("n", "index")):
            found.append((int(named.group(1)), path, body))
    return sorted(found, key=lambda item: item[0])


def next_send(request_path):
    """`(n, path, body)` of the earliest send no waiter has handed on, else
    None."""
    for n, path, body in send_files(request_path):
        if not marker_of(path).exists():
            return n, path, body
    return None


def _newest_taken_send(request_path):
    """The number of the newest send a waiter has handed on, 0 when none."""
    return max((n for n, path, _ in send_files(request_path) if marker_of(path).exists()), default=0)


def send_round_open(request_path):
    """Whether a send round is on: the send part of `review_state` is one of
    `OPEN_ROUND_SENDS`, a waiter has handed a send on and no notes file of the
    review reports `done` since the newest one handed on. In a round the review's
    documents are open to a subagent; a new taken send opens the next round. A
    round that reads `stopped` or `handed_off` is judged from the send files
    alone, so it stays open."""
    parts = review_state(request_path, only=("lifecycle", "send"), exact=False)["parts"]
    send = parts["send"]
    if send in ("stopped", "handed_off"):
        send = _round_state(Path(request_path), parts["lifecycle"])
    return send in OPEN_ROUND_SENDS


def install(compass_vault, shipped_root=None, automatic=False, notable_only=False):
    """Move a project that names a Markdown editor without the preference to
    the browser (`to_web`, whose line leads the result), then run every
    surface's install; one `<name>: <what was done>` line each.
    The line for an editor that installs its extension once per user says so.
    An `automatic` install, run by an update rather than asked for, installs a
    per-user editor's extension only when that editor is the vault's
    `selected_surface`, since the extension lands in the user's editor for
    every project. `notable_only` leaves out the lines that report nothing to
    act on: a surface that installed nothing, and a surface whose `refresh`
    found every file current."""
    moved = to_web(compass_vault)
    lines = [moved] if moved else []
    picked = selected_surface(compass_vault) if automatic else None
    for surface in review_surfaces.SURFACES:
        if automatic and surface.NAME in PER_USER_EDITORS and surface is not picked:
            if not notable_only:
                lines.append(f"{surface.NAME}: installed nothing (reviews of this project do not open in it)")
            continue
        refresh = getattr(surface, "refresh", None) if notable_only else None
        result = (refresh or surface.install)(compass_vault, shipped_root)
        if not result:
            continue
        line = f"{surface.NAME}: {result}"
        if surface.NAME in PER_USER_EDITORS:
            line += " (the extension installs once per user)"
        lines.append(line)
    return lines


def doctor_rows(compass_vault):
    """`(name, status, detail, fix)` per surface, for `compass doctor`: the
    Markdown editors first, then the browser."""
    return [(s.NAME, *s.doctor(compass_vault)) for s in _order_browser_last()]


def extra_doctor_rows(compass_vault):
    """Optional surface health checks with complete labels, in surface order."""
    rows = []
    for surface in review_surfaces.SURFACES:
        extra = getattr(surface, "extra_doctor_rows", None)
        if extra is not None:
            rows.extend(extra(compass_vault))
    return rows
