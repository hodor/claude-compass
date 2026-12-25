// Compass Review: puts the documents Compass asks the human to review in front
// of him, and hands his verdict back.
//
// Protocol (paths relative to the Obsidian vault root, forward slashes):
//   <dir>/<id>.request.json   written by Compass:
//     {"id", "surface"?, "file", "title"?, "return": bool,
//      "files"?: [{"file", "why"}], "project"?, "session"?}
//     files     the documents of a review in walking order, each with a
//               one-line reason; absent for a review of one document
//     project   name of the project the request came from
//     session   id of the Claude Code session that asked
//   <dir>/<id>.changes.diff   written by Compass beside the request when the
//     review lists a document an earlier review listed: git's unified diff
//     (`git diff <sha> -- <file>`, paths from the repository top) of each
//     such file against the commit that earlier review was sent at. Absent
//     for a first review and for files that have not changed. It leaves with
//     the request.
//   <dir>/<id>.seen   written here, empty, when a request addressed to this
//     surface (or to none) is first taken up; tells Compass the plugin holds it
//   <dir>/<id>.notes.<i>.json   written here, whole, for the listed `.html` page
//     at position <i> (the review panel draws the page in a sandboxed frame
//     with the note layer `notes.js`): {"id", "index", "file", "notes", "draft",
//     "status", "tour", "tour_plan"}, read back before the page is told "saved";
//     `compass review --reply`, `--progress` and `--tour` write into it too, and
//     the page receives what they wrote. A page whose tour reaches a step on
//     another document posts `tour-hand`; the panel shows that document's page
//     and sends it `tour-at`, so the tour goes on there.
//   <dir>/<id>.send.<n>.json   written here when the human sends his notes on
//     the page: {"id", "n", "index", "file", "at"}, `n` one past the highest
//     send on disk.
//   obsidian://compass-review?vault=<vault id>&request=<dir>/<id>.request.json
//     with `&at=first-question`, the panel shows the first page that holds a
//     question with no answer and sends it `question-go`. A review with a page
//     that starts its change tour when it loads opens at its top instead.
//   <dir>/<id>.verdict.json   written here when a button is clicked:
//     {"id", "file", "verdict": "approved"|"changes", "notes",
//      "comments": [{"file", "note"}], "edited": [path],
//      "files"?: [{"file", "read", "verdict", "note"?, "index"?}], "at"}
//     file      the first listed document
//     notes     the note typed for the reviewed document; for several
//               documents, one `<name>: <note>` line per noted document
//     comments  one note per file outside the review that the human
//               annotated from the card (empty notes are left out)
//     edited    every file of the review typed in while it was pending, each
//               listed once; an edit counts when Obsidian's `editor-change`
//               event fires for the file, so writes from other programs are
//               not listed
//     files     for several documents only: every listed document in request
//               order with its read mark, its own verdict ("approved" or
//               "changes") and its note, when it has one; the top-level
//               verdict is "approved" when every file is approved, else
//               "changes"
//   <dir>/<id>.verdict.<n>.json   written here instead when a button answers
//     some documents of a several-document review and leaves others open: the
//     same shape, `files` listing only the answered documents, each entry
//     carrying `index`, the document's 0-based position in the request's
//     `files`; `<n>` is the lowest `index` in it. `comments` carries the notes
//     on outside files not sent before, `edited` the answered documents typed
//     in. The review is answered once `<id>.verdict.json` exists or the `<n>`
//     files cover every document.
//   <dir>/<id>.revision.<i>.<k>.json   written here when the human changes the
//     verdict he sent for the document at position `i` while the review is
//     open: the shape of a `<id>.verdict.<n>.json` with one
//     `files` entry, whose `index` is `i`, plus `revision`, the number `k`,
//     counting that document's revisions from 1. Every revision is a new file;
//     no answer or revision is rewritten or removed. A document's current
//     verdict is its highest revision's, else its answer's.
// A review is open until it closes; no revision is written once it is closed.
// It closes when its request file is removed or `<dir>/<id>.closed` exists
// (written by `compass review --close <id>`). A request without
// `revisable: true` also closes once it is answered. A revisable one, once
// answered, closes when a request with a later timestamp (the first 15
// characters of its file name) lists one of its documents, or 24 hours after
// its newest answer or revision (that file's `at`, else its modification
// time). A revisable one-document review is revised the same way, as
// `<id>.revision.0.<k>.json`. Compass writes an empty `.taken`
// beside each answer or revision of a several-document review it has handed
// on.
// <dir> is the Compass vault's tmp/review folder: `tmp/review` when the
// Obsidian vault is the Compass vault, `.compass/tmp/review` when the
// Obsidian vault is the project around it. Other review surfaces share the
// folder; a request whose `surface` names another one is theirs.
//
// A request raises the Obsidian window above whatever has focus, opens the
// first file, and reveals the review panel, a view in the right sidebar that
// stays in place while the human moves around the vault. Under the heading
// "Reviews waiting on you" the panel holds one card per pending review, newest
// first. A card shows the question (the request title, else the first file's
// name), the project and the first six characters of the session, "File i of
// n" with Previous, Next and Next unread (and the Left and Right arrow keys
// while the card has focus), one row per file with its read mark, title, reason
// and note count, and a note field for the file the walk is on. A file is
// marked read when it opens, whether the card opened it or the human did. A
// listed file that is on disk but missing from Obsidian's vault index (the
// desktop file watcher can miss files written while Obsidian runs) is handed to
// the vault adapter to index, when a request arrives and when the file is
// opened; if it is still missing after a short wait, its row says Obsidian has
// not indexed it yet, with a Reload button that runs Obsidian's "Reload app
// without saving" command. While
// a markdown file outside the review is in view, the card also shows an "On this
// file" note field for that file. A summary line counts the files read and the
// notes. A card for one document ends with one Approve and one "Needs
// changes"; "Needs changes" is enabled once there is something to send: a note
// on the file or an outside file, or an edit. A card for several documents
// gives each row its own note field, Approve and "Needs changes"; a click sends
// that document's verdict with its note at once and the other rows stay open.
// "Needs changes" on a row is enabled once the row has a note, an edit or a
// changed choice. Needs changes stays clickable on a row that is not locked: a
// click with no note, edit or changed choice to go with it sends nothing, puts
// focus in that row's note field, outlines it and shows a line under it asking
// for the note. A sent row shows the verdict it stands at and keeps its note
// field and the button of the other verdict enabled while the review is open: a
// click on it sends a revision. A sent row whose file a newer open review
// lists is settled there and takes no revision here. The card ends with
// Approve all, which approves the rows not yet sent that carry no note. A newer
// request that lists an unsent file of an older one replaces it. A review whose
// request says `revisable: true` stays once every document is sent, as an
// answered card (class `is-answered`) at the bottom of the panel, until it
// closes; a newer request listing one of its files closes it at once. The
// answered card is one line, "Answered: <title>, <n> approved, <m> needs
// changes" (class `is-collapsed`), with Change, which opens it to its rows
// with each verdict and the other verdict's button live (and Collapse closes
// it back to the line), and Done, which closes the review by writing
// `<id>.closed`, the marker `compass review --close` writes.
//
// Each listed document carries a one-line bar naming the review and the file's
// place in it, with a button that opens the panel. A click on a card saves the
// editors of the listed files and writes the verdict. Once no review is left,
// Obsidian steps aside (minimize, or hide on macOS) so focus falls back to the
// window that had it before: when a review that arrived by link found this
// window without focus, or, for a review the plugin found at start-up, when
// its request says `return`. Everything the human types lives on
// the review's entry, so redrawing the panel keeps it. A periodic recheck drops
// a review whose request file is gone or whose verdict already exists. It also
// reads manifest.json from the plugin's own folder; when that names a version
// other than the one loaded, the plugin disables itself, has Obsidian read the
// plugin manifests again, enables itself, and the new instance claims the
// pending requests again.
//
// The Compass view panel, a right-sidebar view (view type
// `compass-view-panel`, opened by the "Open Compass view panel" command or the
// ribbon icon), follows the markdown file in view and draws the view that the
// file's `type:` property picks. A type with no view gets one plain line. The
// view for `type: plan` is the plan board, drawn from the plan's task lines
// and read from the vault only:
//   - the lines `- [ ] TASK-n: ... - depends_on: ...` outside code fences and
//     outside `## Wave n elaborated` sections, each with its wave (the nearest
//     `Wave n` or `Phase n` heading; none under `## Later`), its status (done
//     when checked; later under `## Later`; ready when every task it depends
//     on in the plan is done; else waiting) and the TASK ids of its
//     `depends_on` outside parentheses
//   - a dependency graph with one node per task, laid out in a lane per wave
//     and colored by status, and a table with one row per task (id, task,
//     wave, status, depends on); a click on a task's id or on its node opens
//     the plan at the task's line
//   - while a review that lists the plan is pending, the rows of the plan's
//     `| Choice | ... |` table each take Agree or Change with a note. Every
//     changed choice joins the review's note, after the typed text, as one
//     `<choice>: <note>` line in table order (for a review of several files,
//     in the note of the plan's file). Agree adds no line. The answers live on
//     the review, so redrawing the panel keeps them.
// A document whose properties hold `view: views/<name>.js` gets that script's
// drawing in place of the view its `type:` picks. Only a path of the form
// `views/<segments>` (forward slashes, no drive, no empty, dotted or padded
// segment) is read, with the vault adapter. The script text is evaluated as a CommonJS-style
// module whose `module.exports` (or its `default`) is a function, possibly
// async, called with `{app, file, text, el, open}`: `file` is the open
// document, `text` its text, `el` the element to draw into, and `open(path,
// line)` opens a document at a 1-based line. It runs with the vault's full
// access. The script's path stands above the drawing; a refused path or a
// script that is missing, does not parse, throws, rejects or exports no
// function leaves one plain line naming it. Each redraw reads the script again
// and replaces the drawing; a script still running for a document that is no
// longer in view draws nothing on the panel. A document that `open` shows
// leaves the drawing in place while it is the file in view.
// The view for `type: spec` opens with the spec's pipeline strip, then shows
// the spec's Problem and Desired Outcome as the human wrote them and one card
// per decision. The strip draws spec, research, plan, build and validate as one
// row of stages, read from the properties of the plan and research documents
// whose `depends_on` links the spec (the vault's markdown documents are listed
// and read, never written) and from the first such plan's task lines:
//   - a spec that no plan or research document links shows the spec stage alone
//   - each stage has a state (done, current, ready, waiting, todo, none) and a
//     line in plain words; a stage that has a document opens it on a click
//   - a spec or plan whose status is not approved, active or done is a wait;
//     "Waits on you" lists each with an Open button
//   - "Next for Claude" lists the plan's tasks that are ready to run, each
//     opening the plan at its line
//   - a change to any markdown document while the spec is in view redraws the
//     strip
// The decision cards:
//   - the decisions are the `- **D-NN:** text` bullets that `compass decisions`
//     reports, read by the same rules (plain or in a callout, continuation
//     lines, a trailing block id left out, `[deferred]` / `[informational]`
//     tags and discretion subheadings marking a decision as not tracked, code
//     fences ignored); a spec whose decisions cannot be read says so
//   - while a review that lists the spec is pending, each decision card takes
//     Agree or Change with a note. A Change with a blank note is refused, with
//     a hint on the card. Every changed decision joins the review's note, after
//     the typed text, as one `D-NN: <note>` line in spec order. Agree adds no
//     line. The answers live on the review, so redrawing the panel keeps them.
// The view for `type: research` reads the rows of every table whose header
// names a Finding column (number, finding, confidence, grade, evidence):
//   - one bar per section, in document order, splitting its findings by
//     confidence (a mixed rating counts once, as its leading level; a finding
//     with no rating counts as unrated)
//   - one filter button per confidence level; a finding with no rating stays
//     under every filter, and the bars keep counting the whole document
//   - one row per shown finding with its evidence; a click on the row opens the
//     research document at the finding's line
// While a review that lists a plan, spec or research document is pending and
// has a `.changes.diff` holding changes to that document, its view opens with
// "Changed since you last saw it":
//   - one group per heading of the document that holds a change, in document
//     order; a hunk belongs to the heading above its first changed line, a
//     removed line to the section it was removed from, and changes above the
//     first heading to "Top of the document"
//   - each hunk shows its lines (unchanged, removed, added) with the words that
//     differ between a removed line and the added line that replaces it marked
//   - a click on a hunk's Open control opens the document at its first changed
//     line
// The view for `type: loop` charts the runs in the `ledger.jsonl` that sits in
// the loop document's own folder, with two charts drawn through Obsidian's own
// Mermaid (`loadMermaid()` then `mermaid.render`):
//   - a run record (`"type":"run"`) with a numeric `reading_after.value` is a
//     point; a run whose `reading_after` is null (throttled, or already at the
//     set point) carries no reading and is left out, as are records of other
//     types
//   - one chart plots the reading after each run, the other the cost of the
//     same runs; the cost axis is labelled an estimate, since on a
//     subscription `cost_usd` is not a charge
//   - a ledger line that is not a JSON object is skipped and counted in one
//     line above the charts
//   - a ledger with no run that carries a reading, or a Mermaid that fails to
//     load or render, gives one plain line in place of the charts
//   - a change to the ledger redraws the charts; a chart that finishes after
//     the human moved to another document draws nothing
// The views only read the vault.

const { Plugin, ItemView, Notice, MarkdownView, loadMermaid, addIcon, setIcon } = require("obsidian");

// BEGIN COMPASS ICONS: generated by `compass icons build`, edit icons/svg instead
/*
ISC License

Copyright (c) 2026 Lucide Icons and Contributors

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

---

The following Lucide icons are derived from the Feather project:

airplay, alert-circle, alert-octagon, alert-triangle, aperture, arrow-down-circle, arrow-down-left, arrow-down-right, arrow-down, arrow-left-circle, arrow-left, arrow-right-circle, arrow-right, arrow-up-circle, arrow-up-left, arrow-up-right, arrow-up, at-sign, calendar, cast, check, chevron-down, chevron-left, chevron-right, chevron-up, chevrons-down, chevrons-left, chevrons-right, chevrons-up, circle, clipboard, clock, code, columns, command, compass, corner-down-left, corner-down-right, corner-left-down, corner-left-up, corner-right-down, corner-right-up, corner-up-left, corner-up-right, crosshair, database, divide-circle, divide-square, dollar-sign, download, external-link, feather, frown, hash, headphones, help-circle, info, italic, key, layout, life-buoy, link-2, link, loader, lock, log-in, log-out, maximize, meh, minimize, minimize-2, minus-circle, minus-square, minus, monitor, moon, more-horizontal, more-vertical, move, music, navigation-2, navigation, octagon, pause-circle, percent, plus-circle, plus-square, plus, power, radio, rss, search, server, share, shopping-bag, sidebar, smartphone, smile, square, table-2, tablet, target, terminal, trash-2, trash, triangle, tv, type, upload, x-circle, x-octagon, x-square, x, zoom-in, zoom-out

The MIT License (MIT) (for the icons listed above)

Copyright (c) 2013-present Cole Bemis

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
const COMPASS_ICONS = {
  "compass-circle-check": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><circle cx=\"50\" cy=\"50\" r=\"41.667\"/><path d=\"m 66.667 37.5 -22.917 22.917 L 33.333 50\"/></g>",
  "compass-layout-dashboard": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><rect width=\"29.167\" height=\"37.5\" x=\"12.5\" y=\"12.5\" rx=\"4.167\"/><rect width=\"29.167\" height=\"20.833\" x=\"58.333\" y=\"12.5\" rx=\"4.167\"/><rect width=\"29.167\" height=\"37.5\" x=\"58.333\" y=\"50\" rx=\"4.167\"/><rect width=\"29.167\" height=\"20.833\" x=\"12.5\" y=\"66.667\" rx=\"4.167\"/></g>",
  "compass-hourglass": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 20.833 91.667 h 58.333\"/><path d=\"M 20.833 8.333 h 58.333\"/><path d=\"M 70.833 91.667 v -17.383 a 8.333 8.333 0 0 0 -2.442 -5.892 L 50 50 l -18.392 18.392 A 8.333 8.333 0 0 0 29.167 74.283 V 91.667\"/><path d=\"M 29.167 8.333 v 17.383 a 8.333 8.333 0 0 0 2.442 5.892 L 50 50 l 18.392 -18.392 A 8.333 8.333 0 0 0 70.833 25.717 V 8.333\"/></g>",
  "compass-thumbs-up": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 62.5 24.5 58.333 41.667 h 24.292 a 8.333 8.333 0 0 1 8 10.667 l -9.708 33.333 A 8.333 8.333 0 0 1 72.917 91.667 H 16.667 a 8.333 8.333 0 0 1 -8.333 -8.333 v -33.333 a 8.333 8.333 0 0 1 8.333 -8.333 h 11.5 a 8.333 8.333 0 0 0 7.458 -4.625 L 50 8.333 a 13.042 13.042 0 0 1 12.5 16.167\"/><path d=\"M 29.167 41.667 v 50\"/></g>",
  "compass-pencil-line": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 54.167 87.5 h 33.333\"/><path d=\"m 62.5 20.833 16.667 16.667\"/><path d=\"M 88.225 28.383 a 4.167 4.167 0 0 0 -16.608 -16.613 L 16.008 67.392 a 8.333 8.333 0 0 0 -2.083 3.458 l -5.504 18.133 a 2.083 2.083 0 0 0 2.596 2.592 l 18.137 -5.5 a 8.333 8.333 0 0 0 3.458 -2.071 z\"/></g>",
  "compass-message-square": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 91.667 70.833 a 8.333 8.333 0 0 1 -8.333 8.333 H 28.45 a 8.333 8.333 0 0 0 -5.892 2.442 l -9.175 9.175 A 2.958 2.958 0 0 1 8.333 88.692 V 20.833 a 8.333 8.333 0 0 1 8.333 -8.333 h 66.667 a 8.333 8.333 0 0 1 8.333 8.333 z\"/></g>",
  "compass-flask-conical": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 58.333 8.333 v 25 a 8.333 8.333 0 0 0 1.021 4 l 22.958 42 A 8.333 8.333 0 0 1 75 91.667 H 25 a 8.333 8.333 0 0 1 -7.312 -12.333 l 22.958 -42 A 8.333 8.333 0 0 0 41.667 33.333 V 8.333\"/><path d=\"M 26.888 62.5 h 46.225\"/><path d=\"M 35.417 8.333 h 29.167\"/></g>",
  "compass-lightbulb": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 62.5 58.333 c 0.833 -4.167 2.917 -7.083 6.25 -10.417 4.167 -3.75 6.25 -9.167 6.25 -14.583 A 25 25 0 0 0 25 33.333 c 0 4.167 0.833 9.167 6.25 14.583 2.917 2.917 5.417 6.25 6.25 10.417\"/><path d=\"M 37.5 75 h 25\"/><path d=\"M 41.667 91.667 h 16.667\"/></g>",
  "compass-square-check": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><rect width=\"75\" height=\"75\" x=\"12.5\" y=\"12.5\" rx=\"8.333\"/><path d=\"m 66.667 37.5 -22.917 22.917 L 33.333 50\"/></g>",
  "compass-loader-circle": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 87.5 50 a 37.5 37.5 0 1 1 -25.912 -35.667\"/></g>",
  "compass-circle-play": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 37.5 37.512 a 4.167 4.167 0 0 1 6.321 -3.579 l 20.821 12.487 a 4.167 4.167 0 0 1 0 7.158 l -20.821 12.487 A 4.167 4.167 0 0 1 37.5 62.483 z\"/><circle cx=\"50\" cy=\"50\" r=\"41.667\"/></g>",
  "compass-lock": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><rect width=\"75\" height=\"45.833\" x=\"12.5\" y=\"45.833\" rx=\"8.333\" ry=\"8.333\"/><path d=\"M 29.167 45.833 V 29.167 a 20.833 20.833 0 0 1 41.667 0 v 16.667\"/></g>",
  "compass-circle-dashed": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 42.083 9.092 a 41.667 41.667 0 0 1 15.833 0\"/><path d=\"M 57.917 90.908 a 41.667 41.667 0 0 1 -15.833 0\"/><path d=\"M 73.371 15.504 a 41.667 41.667 0 0 1 11.208 11.25\"/><path d=\"M 9.092 57.917 a 41.667 41.667 0 0 1 0 -15.833\"/><path d=\"M 84.496 73.371 a 41.667 41.667 0 0 1 -11.25 11.208\"/><path d=\"M 90.908 42.083 a 41.667 41.667 0 0 1 0 15.833\"/><path d=\"M 15.504 26.629 a 41.667 41.667 0 0 1 11.25 -11.208\"/><path d=\"M 26.629 84.496 a 41.667 41.667 0 0 1 -11.208 -11.25\"/></g>",
  "compass-face-slightly-smiling": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 62.5 41.667 V 37.5\"/><path d=\"M 68.633 62.5 a 25 25 0 0 1 -37.262 0\"/><path d=\"M 37.5 41.667 V 37.5\"/><circle cx=\"50\" cy=\"50\" r=\"41.667\"/></g>",
  "compass-face-slightly-frowning": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 62.5 41.667 V 37.5\"/><path d=\"M 37.5 41.667 V 37.5\"/><path d=\"M 37.5 66.667 a 20.833 20.833 0 0 1 25 0\"/><circle cx=\"50\" cy=\"50\" r=\"41.667\"/></g>",
  "compass-check-check": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 75 25 29.167 70.833 l -20.833 -20.833\"/><path d=\"m 91.667 41.667 -31.25 31.25 L 54.167 66.667\"/></g>",
  "compass-minimize-2": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"m 58.333 41.667 29.167 -29.167\"/><path d=\"M 83.333 41.667 h -25 V 16.667\"/><path d=\"m 12.5 87.5 29.167 -29.167\"/><path d=\"M 16.667 58.333 h 25 v 25\"/></g>",
  "compass-square-dashed-mouse-pointer": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 50.142 52.837 a 2.075 2.075 0 0 1 2.696 -2.696 l 37.5 14.583 a 2.083 2.083 0 0 1 -0.138 3.929 l -14.35 4.45 a 4.167 4.167 0 0 0 -2.75 2.75 l -4.446 14.346 a 2.083 2.083 0 0 1 -3.929 0.138 z\"/><path d=\"M 20.833 12.5 a 8.333 8.333 0 0 0 -8.333 8.333\"/><path d=\"M 79.167 12.5 a 8.333 8.333 0 0 1 8.333 8.333\"/><path d=\"M 20.833 87.5 a 8.333 8.333 0 0 1 -8.333 -8.333\"/><path d=\"M 37.5 12.5 h 4.167\"/><path d=\"M 37.5 87.5 h 8.333\"/><path d=\"M 58.333 12.5 h 4.167\"/><path d=\"M 12.5 37.5 v 4.167\"/><path d=\"M 87.5 37.5 v 8.333\"/><path d=\"M 12.5 58.333 v 4.167\"/></g>",
  "compass-file-pen-line": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 59.85 56.808 a 8.333 8.333 0 0 0 -2.108 3.558 l -3.488 11.958 a 2.083 2.083 0 0 0 2.583 2.583 l 11.958 -3.488 a 8.333 8.333 0 0 0 3.558 -2.108 l 16.721 -16.704 a 4.167 4.167 0 0 0 -12.517 -12.517 z\"/><path d=\"M 60.363 32.742 A 4.167 4.167 0 0 1 58.333 29.167 V 8.333\"/><path d=\"M 83.333 81.854 V 83.333 a 8.333 8.333 0 0 1 -8.333 8.333 H 25 a 8.333 8.333 0 0 1 -8.333 -8.333 V 16.667 a 8.333 8.333 0 0 1 8.333 -8.333 h 33.333 a 10 10 0 0 1 7.1 2.942 l 10.483 10.483\"/><path d=\"M 33.333 75 h 4.167\"/></g>",
  "compass-chevron-left": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"m 62.5 75 -25 -25 25 -25\"/></g>",
  "compass-chevron-right": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"m 37.5 75 25 -25 -25 -25\"/></g>",
  "compass-git-compare": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><circle cx=\"75\" cy=\"75\" r=\"12.5\"/><circle cx=\"25\" cy=\"25\" r=\"12.5\"/><path d=\"M 54.167 25 h 12.5 a 8.333 8.333 0 0 1 8.333 8.333 v 29.167\"/><path d=\"M 45.833 75 H 33.333 a 8.333 8.333 0 0 1 -8.333 -8.333 V 37.5\"/></g>",
  "compass-check": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"M 83.333 25 37.5 70.833 l -20.833 -20.833\"/></g>",
  "compass-triangle-exclamation-point": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><path d=\"m 90.542 75 -33.333 -58.333 a 8.333 8.333 0 0 0 -14.5 0 l -33.333 58.333 A 8.333 8.333 0 0 0 16.667 87.5 h 66.667 a 8.333 8.333 0 0 0 7.208 -12.5\"/><path d=\"M 50 37.5 v 16.667\"/><path d=\"M 50 70.833 h 0.042\"/></g>",
  "compass-circle-x": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><circle cx=\"50\" cy=\"50\" r=\"41.667\"/><path d=\"m 62.5 37.5 -25 25\"/><path d=\"m 37.5 37.5 25 25\"/></g>",
  "compass-info": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" style=\"stroke-width:var(--icon-stroke)\"><circle cx=\"50\" cy=\"50\" r=\"41.667\"/><path d=\"M 50 66.667 v -16.667\"/><path d=\"M 50 33.333 h 0.042\"/></g>",
};
// END COMPASS ICONS

// The Compass icon of each meaning the add-on shows.
const ICON = {
  review: "compass-circle-check",
  view: "compass-layout-dashboard",
  waitingOnYou: "compass-hourglass",
  approved: "compass-thumbs-up",
  needsChanges: "compass-pencil-line",
  note: "compass-message-square",
  done: "compass-square-check",
  current: "compass-loader-circle",
  ready: "compass-circle-play",
  waiting: "compass-lock",
  later: "compass-circle-dashed",
  info: "compass-info",
  warning: "compass-triangle-exclamation-point",
};

// The icon of each task status and each pipeline stage state; a stage that is
// not started or has no document has none.
const STATUS_ICON = { done: ICON.done, ready: ICON.ready, waiting: ICON.waiting, later: ICON.later };
const STAGE_ICON = { done: ICON.done, current: ICON.current, ready: ICON.ready, waiting: ICON.waitingOnYou };

// Draws the icon `id` as the first child of `parent`, hidden from screen
// readers because the words beside it carry the meaning. The icon is drawn
// again each time, so it survives a `setText` that emptied `parent`. An
// Obsidian whose `setIcon` is missing or throws shows the words alone.
function withIcon(parent, id, cls = "") {
  if (!id) return null;
  const icon = parent.createSpan({ cls: `compass-icon ${cls}`.trim() });
  try {
    setIcon(icon, id);
  } catch (_) {
    icon.remove();
    return null;
  }
  icon.setAttribute("aria-hidden", "true");
  parent.insertBefore(icon, parent.firstChild || null);
  return icon;
}

const REVIEW_DIRS = ["tmp/review", ".compass/tmp/review"];
const SURFACE = "obsidian";
const PLUGIN_ID = "compass-review";
const CARRIED_FILE = "carried-reviews.json";
const RELOAD_REQUEST_FILE = "reload-request.json";
const BUNDLED_PLUGIN_FILES = {
  "compass-review": ["main.js", "manifest.json", "styles.css"],
  fountain: ["main.js", "manifest.json", "styles.css", "LICENSE"],
};
const RELOAD_RECOVERY = 'Save your open files, trust the vault or enable community plugins, then run "Reload app without saving" before touching plugin switches. If the entry was dropped, switch Fountain on in Settings > Community plugins.';
const VERDICTS = ["approved", "changes"];

const RELOAD_RETRY_MS = 2000;
// The key on the app under which the version a reload was made for is kept,
// so the instance the reload loaded knows it too.
const RELOAD_MARK = "compassReviewReloadedFor";
const RECHECK_MS = 5000;
const FINISHED_HOLD_MS = 6000;
// A revisable review closes this long after its newest answer or revision.
const REVISE_MS = 24 * 3600 * 1000;
// The characters of a request file name that hold its timestamp.
const STAMP = 15;
// How long a file the vault adapter was asked to index is waited on, and how
// often the vault index is checked meanwhile.
const INDEX_WAIT_MS = 1000;
const INDEX_POLL_MS = 50;
const UNINDEXED_TEXT = "Obsidian has not indexed this file yet: reload Obsidian (Ctrl+P, Reload app without saving)";
const PANEL_TYPE = "compass-review-panel";
const VIEW_TYPE = "compass-view-panel";

// A listed file that is on disk but missing from Obsidian's vault index after
// the adapter was asked to index it.
class UnindexedError extends Error {
  constructor(path) {
    super(`Obsidian has not indexed ${path} yet`);
    this.path = path;
  }
}

function electronRemote() {
  const electron = require("electron");
  return electron.remote || require("@electron/remote");
}

// The mark, note, own verdict (null until sent) and whether it was sent, for one
// listed file.
function newState() {
  return { read: false, note: "", verdict: null, sent: false, moved: false };
}

function verdictPathFor(requestPath) {
  return requestPath.replace(/\.request\.json$/, ".verdict.json");
}

// The `<id>.moved.<i>` marker: a newer review took over document `<i>` of a
// several-document review while it was unanswered here, and the review's
// other documents stay open.
function movedPathFor(requestPath, index) {
  return requestPath.replace(/\.request\.json$/, `.moved.${index}`);
}

// The positions of a `count`-document review that a newer review took over.
async function movedPositions(adapter, requestPath, count) {
  const moved = new Set();
  for (let i = 0; i < count; i++) if (await adapter.exists(movedPathFor(requestPath, i))) moved.add(i);
  return moved;
}

// The `<id>.verdict.<n>.json` file answering the documents from position `n`.
function partialPathFor(requestPath, n) {
  return requestPath.replace(/\.request\.json$/, `.verdict.${n}.json`);
}

// The answers to some documents of a request, as `[{n, answer}]`: every
// `<id>.verdict.<n>.json` beside it that parses.
async function partialAnswers(adapter, requestPath) {
  const slash = requestPath.lastIndexOf("/");
  const dir = slash < 0 ? "" : requestPath.slice(0, slash);
  const prefix = requestPath.slice(slash + 1).replace(/\.request\.json$/, ".verdict.");
  const found = [];
  let names = [];
  try {
    names = (await adapter.list(dir)).files;
  } catch (e) {
    return found;
  }
  for (const full of names) {
    const name = full.slice(full.lastIndexOf("/") + 1);
    const named = name.startsWith(prefix) && /^(\d+)\.json$/.exec(name.slice(prefix.length));
    if (!named) continue;
    try {
      const answer = JSON.parse(await adapter.read(full));
      if (answer && Array.isArray(answer.files)) found.push({ n: Number(named[1]), answer });
    } catch (e) {
      // a file still being written is read on the next look
    }
  }
  return found.sort((a, b) => a.n - b.n);
}

// The `<id>.revision.<i>.<k>.json` file: revision `k` of the document at `i`.
function revisionPathFor(requestPath, i, k) {
  return requestPath.replace(/\.request\.json$/, `.revision.${i}.${k}.json`);
}

// The revisions of a request's documents, as `[{i, k, answer}]` by position
// then number: every `<id>.revision.<i>.<k>.json` beside it that parses and
// whose one entry carries index `i`.
async function revisionAnswers(adapter, requestPath) {
  const slash = requestPath.lastIndexOf("/");
  const dir = slash < 0 ? "" : requestPath.slice(0, slash);
  const prefix = requestPath.slice(slash + 1).replace(/\.request\.json$/, ".revision.");
  const found = [];
  let names = [];
  try {
    names = (await adapter.list(dir)).files;
  } catch (e) {
    return found;
  }
  for (const full of names) {
    const name = full.slice(full.lastIndexOf("/") + 1);
    const named = name.startsWith(prefix) && /^(\d+)\.(\d+)\.json$/.exec(name.slice(prefix.length));
    if (!named) continue;
    const i = Number(named[1]);
    try {
      const answer = JSON.parse(await adapter.read(full));
      const item = answer && Array.isArray(answer.files) && answer.files.length === 1 ? answer.files[0] : null;
      if (item && item.index === i) found.push({ i, k: Number(named[2]), answer });
    } catch (e) {
      // a file still being written is read on the next look
    }
  }
  return found.sort((a, b) => a.i - b.i || a.k - b.k);
}

// The positions of the documents the `<id>.verdict.<n>.json` files answer.
async function answeredPositions(adapter, requestPath, count) {
  const covered = new Set();
  for (const { answer } of await partialAnswers(adapter, requestPath)) {
    for (const item of answer.files) {
      if (item && Number.isInteger(item.index) && item.index >= 0 && item.index < count) covered.add(item.index);
    }
  }
  return covered;
}

// Whether a request with `count` documents is answered: its `<id>.verdict.json`
// exists, or the `<n>` files cover every document of a several-document review.
async function isAnswered(adapter, requestPath, count) {
  if (await adapter.exists(verdictPathFor(requestPath))) return true;
  if (count < 2) return false;
  const settled = await answeredPositions(adapter, requestPath, count);
  for (const i of await movedPositions(adapter, requestPath, count)) settled.add(i);
  return settled.size >= count;
}

// The `<id>.closed` marker beside a request.
function closedPathFor(requestPath) {
  return requestPath.replace(/\.request\.json$/, ".closed");
}

// When an answer was written, in milliseconds: its `at` when that parses as a
// time with a zone, else the file's modification time when the adapter
// reports it, else null.
async function writtenAt(adapter, path, answer) {
  if (answer && typeof answer.at === "string" && /(Z|[+-]\d\d:?\d\d)$/.test(answer.at)) {
    const t = Date.parse(answer.at);
    if (!Number.isNaN(t)) return t;
  }
  try {
    const stat = typeof adapter.stat === "function" ? await adapter.stat(path) : null;
    return stat && typeof stat.mtime === "number" ? stat.mtime : null;
  } catch (e) {
    return null;
  }
}

// The time of the newest answer or revision of a request, or null.
async function lastAnsweredAt(adapter, requestPath) {
  const times = [];
  const whole = verdictPathFor(requestPath);
  if (await adapter.exists(whole)) {
    let answer = null;
    try {
      answer = JSON.parse(await adapter.read(whole));
    } catch (e) {
      answer = null;
    }
    times.push(await writtenAt(adapter, whole, answer));
  }
  for (const { n, answer } of await partialAnswers(adapter, requestPath)) times.push(await writtenAt(adapter, partialPathFor(requestPath, n), answer));
  for (const { i, k, answer } of await revisionAnswers(adapter, requestPath)) times.push(await writtenAt(adapter, revisionPathFor(requestPath, i, k), answer));
  const known = times.filter((t) => typeof t === "number");
  return known.length > 0 ? Math.max(...known) : null;
}

// The files listed by the requests with a later timestamp (the first STAMP
// characters of the file name) in the same folder. A page to read is later
// only for a page to read.
async function laterFiles(adapter, requestPath, request) {
  const slash = requestPath.lastIndexOf("/");
  const dir = slash < 0 ? "" : requestPath.slice(0, slash);
  const stamp = requestPath.slice(slash + 1, slash + 1 + STAMP);
  const found = new Set();
  let names = [];
  try {
    names = (await adapter.list(dir)).files;
  } catch (e) {
    return found;
  }
  for (const full of names) {
    const name = full.slice(full.lastIndexOf("/") + 1);
    if (!name.endsWith(".request.json") || name.slice(0, STAMP) <= stamp) continue;
    try {
      const later = JSON.parse(await adapter.read(full));
      if (later && (request.read_only === true || later.read_only !== true)) for (const f of filesOf(later)) found.add(f.file);
    } catch (e) {
      // a request still being written is read on the next look
    }
  }
  return found;
}

// Whether two file names are a record and the page paired with it.
function isPair(a, b) {
  const stem = (name) => name.replace(/\.(md|html)$/i, "");
  return stem(a) === stem(b) && ((/\.md$/i.test(a) && /\.html$/i.test(b)) || (/\.html$/i.test(a) && /\.md$/i.test(b)));
}

// The positions a newer review holds: moved there, or listed by a later
// request (`later`), itself or as the record or page paired with it.
async function takenOverPositions(adapter, requestPath, files, later) {
  const taken = await movedPositions(adapter, requestPath, files.length);
  files.forEach((f, i) => {
    if (later.has(f.file) || files.some((g) => later.has(g.file) && isPair(f.file, g.file))) taken.add(i);
  });
  return taken;
}

// Whether no waiter has handed on an answer or revision of the request, or
// its newest send.
async function holdsUntaken(adapter, requestPath) {
  const slash = requestPath.lastIndexOf("/");
  const stem = requestPath.slice(slash + 1).replace(/\.request\.json$/, ".");
  let names = [];
  try {
    names = (await adapter.list(slash < 0 ? "" : requestPath.slice(0, slash))).files;
  } catch (e) {
    return false;
  }
  const untaken = async (path) => !(await adapter.exists(path.replace(/\.json$/, ".taken")));
  let newest = null;
  for (const full of names) {
    const name = full.slice(full.lastIndexOf("/") + 1);
    const named = name.startsWith(stem) && /^(verdict(?:\.\d+)?|revision\.\d+\.\d+|send\.(\d+))\.json$/.exec(name.slice(stem.length));
    if (!named) continue;
    if (named[2] === undefined) {
      if (await untaken(full)) return true;
    } else if (!newest || Number(named[2]) > newest.n) newest = { n: Number(named[2]), path: full };
  }
  return newest !== null && (await untaken(newest.path));
}

// Whether a review is closed: its request file is gone or `<id>.closed`
// exists; a request without `revisable: true` once it is answered; a
// revisable one once it is answered and either newer reviews hold every one of
// its documents, or REVISE_MS have passed since its newest answer or revision
// with every answer and send handed on.
async function isClosed(adapter, requestPath, request, now = Date.now()) {
  if (!(await adapter.exists(requestPath)) || (await adapter.exists(closedPathFor(requestPath)))) return true;
  const files = filesOf(request);
  const answered = await isAnswered(adapter, requestPath, files.length);
  if (request.revisable !== true || !answered) return answered;
  const later = await laterFiles(adapter, requestPath, request);
  const gone = await takenOverPositions(adapter, requestPath, files, later);
  const listed = files.some((f) => later.has(f.file));
  if (listed && (request.read_only === true || gone.size >= files.length)) return true;
  const newest = await lastAnsweredAt(adapter, requestPath);
  return newest !== null && now - newest >= REVISE_MS && !(await holdsUntaken(adapter, requestPath));
}

function baseName(path) {
  return path.split("/").pop().replace(/\.md$/, "");
}

class ReviewPanelView extends ItemView {
  constructor(leaf, plugin) {
    super(leaf);
    this.plugin = plugin;
  }

  getViewType() {
    return PANEL_TYPE;
  }

  getDisplayText() {
    return "Compass Review";
  }

  getIcon() {
    return ICON.review;
  }

  async onOpen() {
    this.contentEl.addClass("compass-review-panel");
    this.plugin.drawPanel(this);
  }
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function setClass(el, cls, on) {
  el.removeClass(cls);
  if (on) el.addClass(cls);
}

// The element holding keyboard focus inside `root`, as {el, card, field,
// value, start, end}: `card` is the id of the review card around it, `field`
// the `data-field` key of a text field (null for a card itself), `value` its
// text and `start`/`end` its selection. Null when focus is outside `root`.
function focusedField(root) {
  const el = typeof document !== "undefined" ? document.activeElement : null;
  if (!el || el === root || typeof root.contains !== "function" || !root.contains(el)) return null;
  const card = typeof el.closest === "function" ? el.closest(".compass-review-card") : null;
  return {
    el,
    card: card ? card.dataset.id : null,
    field: (el.dataset && el.dataset.field) || null,
    value: el.value,
    start: el.selectionStart,
    end: el.selectionEnd,
  };
}

// Gives focus back to what `saved` (from focusedField) describes when a
// redraw took it away: the same element while it is still in `root`, else the
// text field with the same key in the same card, else that card. A text field
// gets its typed text and its caret or selection back.
function restoreFocus(root, saved) {
  if (!saved || document.activeElement === saved.el) return;
  let el = root.contains(saved.el) ? saved.el : null;
  if (!el) {
    const card = saved.card === null ? null : Array.from(root.querySelectorAll(".compass-review-card")).find((c) => c.dataset.id === saved.card);
    if (saved.field) {
      const scope = card || root;
      el = Array.from(scope.querySelectorAll("textarea")).find((t) => t.dataset.field === saved.field) || null;
    } else {
      el = card || null;
    }
  }
  if (!el || typeof el.focus !== "function") return;
  if (saved.field && typeof saved.value === "string" && el.value !== saved.value) el.value = saved.value;
  el.focus();
  if (saved.field && Number.isInteger(saved.start) && Number.isInteger(saved.end) && typeof el.setSelectionRange === "function") {
    el.setSelectionRange(saved.start, saved.end);
  }
}

// The documents a request lists, in walking order; a request without a `files`
// list reviews its one `file`.
function filesOf(request) {
  if (Array.isArray(request.files) && request.files.length > 0) {
    return request.files.map((f) => ({ file: f.file, why: typeof f.why === "string" ? f.why : "" }));
  }
  return [{ file: request.file, why: "" }];
}

const SERVE_FILE = "serve.json";
const REQUEST_SUFFIX = ".request.json";
const REVIEW_ID = /^[A-Za-z0-9_-]{1,80}$/;
const PROBE_MS = 3000;
const PING_BYTES = 4096;
const COMPASS_FOLDER = ".compass/";

function listedNames(dir, path, surface) {
  const inCompass = dir === REVIEW_DIRS[0];
  const fromProject = inCompass ? `${COMPASS_FOLDER}${path}` : path;
  const fromCompass = inCompass ? path : path.startsWith(COMPASS_FOLDER) ? path.slice(COMPASS_FOLDER.length) : null;
  if (surface === "web") return [fromCompass, fromProject.startsWith(COMPASS_FOLDER) ? fromProject : null].filter((n) => n !== null);
  if (surface === "vscode" || surface === "cursor") return [fromProject];
  return [path];
}

function requestedPaths(request) {
  const entries = Array.isArray(request.files) ? request.files : [];
  let names = entries.filter((f) => f && typeof f.file === "string").map((f) => f.file);
  if (names.length === 0 && typeof request.file === "string") names = [request.file];
  return names.map((name) => name.replace(/\\/g, "/"));
}

async function openReviewOf(adapter, dir, path) {
  const { files } = await adapter.list(dir);
  const requests = files
    .map((full) => full.split("/").pop())
    .filter((name) => name.endsWith(REQUEST_SUFFIX))
    .sort()
    .reverse();
  for (const name of requests) {
    const id = name.slice(0, -REQUEST_SUFFIX.length);
    if (!REVIEW_ID.test(id)) continue;
    if (await adapter.exists(`${dir}/${id}.closed`)) continue;
    let request;
    try {
      request = JSON.parse(await adapter.read(`${dir}/${name}`));
    } catch (_) {
      continue;
    }
    if (!request || typeof request !== "object" || Array.isArray(request)) continue;
    const names = listedNames(dir, path, request.surface);
    if (requestedPaths(request).some((listed) => names.includes(listed))) return id;
  }
  return null;
}

function serviceOf(serveText) {
  let info;
  try {
    info = JSON.parse(serveText);
  } catch (_) {
    return null;
  }
  if (!info || !Number.isInteger(info.port) || info.port <= 0 || info.port > 65535) return null;
  if (typeof info.secret !== "string" || !info.secret) return null;
  return { port: info.port, secret: info.secret };
}

function barAddress(service, id) {
  const token = require("crypto").createHmac("sha256", Buffer.from(service.secret, "utf8")).update(id, "utf8").digest("hex");
  return `http://127.0.0.1:${service.port}/r/${id}/${token}`;
}

// Whether the program on the service's port proves it holds the project's
// secret: its `/ping` answers a nonce made for this question with the
// HMAC-SHA256 that only a holder of the secret can compute.
function serviceProves(service) {
  const nonce = require("crypto").randomBytes(32).toString("hex");
  return new Promise((resolve) => {
    const request = require("http").get({ host: "127.0.0.1", port: service.port, path: `/ping?nonce=${nonce}`, timeout: PROBE_MS }, (response) => {
      const chunks = [];
      let length = 0;
      response.on("data", (chunk) => {
        length += chunk.length;
        if (length > PING_BYTES) request.destroy();
        else chunks.push(chunk);
      });
      response.on("end", () => resolve(length <= PING_BYTES && provesService(service, nonce, Buffer.concat(chunks).toString("utf8"))));
      response.on("error", () => resolve(false));
      response.on("close", () => resolve(false));
    });
    request.on("timeout", () => request.destroy());
    request.on("error", () => resolve(false));
  });
}

// Whether `text`, an answer of `/ping?nonce=<nonce>`, holds the service's proof.
function provesService(service, nonce, text) {
  let answer;
  try {
    answer = JSON.parse(text);
  } catch (e) {
    return false;
  }
  if (!answer || answer.service !== "compass-review" || typeof answer.proof !== "string") return false;
  const expected = Buffer.from(require("crypto").createHmac("sha256", Buffer.from(service.secret, "utf8")).update(`ping\0compass-review\0${nonce}`, "utf8").digest("hex"), "utf8");
  const given = Buffer.from(answer.proof, "utf8");
  return given.length === expected.length && require("crypto").timingSafeEqual(given, expected);
}

async function openInBrowser(url) {
  try {
    const shell = require("electron").shell;
    if (shell && typeof shell.openExternal === "function") {
      await shell.openExternal(url);
      return true;
    }
  } catch (_) {
  }
  try {
    window.open(url);
    return true;
  } catch (_) {
    return false;
  }
}

class ViewPanelView extends ItemView {
  constructor(leaf, plugin) {
    super(leaf);
    this.plugin = plugin;
    this.drawSeq = 0;
    this.heldPath = null;
    this.scriptPath = null;
    this.runToken = null;
    // the draw whose Mermaid charts may still land on the panel
    this.chartToken = null;
    // research path -> {high, medium, low}: the confidence filters switched on
    this.confOn = new Map();
  }

  getViewType() {
    return VIEW_TYPE;
  }

  getDisplayText() {
    return "Compass View";
  }

  getIcon() {
    return ICON.view;
  }

  async onOpen() {
    this.contentEl.addClass("compass-view-panel");
    await this.plugin.drawViewPanel(this);
  }
}

// ---- reading a document: properties, fences, tables, plan tasks ----

const META_KEYS = "complexity|files|depends_on|decisions|lessons|commit-upfront";

function linesOf(text) {
  return String(text).replace(/^\uFEFF/, "").split(/\r?\n/);
}

// The properties block at the very start of a document: its simple
// `key: value` lines, and the index of the first line after it.
function propertiesOf(lines) {
  if (lines.length === 0 || lines[0].trimEnd() !== "---") return { props: {}, end: 0 };
  for (let i = 1; i < lines.length; i++) {
    if (lines[i].trimEnd() !== "---") continue;
    const props = {};
    for (const line of lines.slice(1, i)) {
      const m = /^([A-Za-z_][\w-]*):[ \t]*(.*?)[ \t]*$/.exec(line);
      if (!m || m[1] in props) continue;
      props[m[1]] = /^(".*"|'.*')$/.test(m[2]) ? m[2].slice(1, -1) : m[2];
    }
    return { props, end: i + 1 };
  }
  return { props: {}, end: 0 };
}

function typeOf(text) {
  const { props } = propertiesOf(linesOf(text));
  return props.type || null;
}

// The view a document gets: "plan", "spec", "research" or "loop" for the
// document of that `type:`, null for any other type or none.
function viewFor(text) {
  const type = typeOf(text);
  return type === "plan" || type === "spec" || type === "research" || type === "loop" ? type : null;
}

// The vault path a document's `view:` property names, or null when it has
// none.
function viewScriptOf(text) {
  const { props } = propertiesOf(linesOf(text));
  return props.view ? props.view : null;
}

// Whether a `view:` value may be read and run: a vault path of the form
// `views/<segments>` with forward slashes and no drive, each segment non-empty,
// free of leading and trailing whitespace, and not made of dots alone.
function viewScriptAllowed(path) {
  if (!path.startsWith("views/") || path.includes("\\") || path.includes(":")) return false;
  return path.split("/").every((segment) => segment !== "" && segment === segment.trim() && !/^\.+$/.test(segment));
}

// The function a view script exports. The script text is the body of a
// CommonJS-style module: `module.exports`, or its `default` property, is the
// function. Throws when the text does not parse, throws while loading, or
// exports no function.
function loadViewScript(source) {
  const module = { exports: {} };
  new Function("module", "exports", source)(module, module.exports);
  const out = module.exports;
  if (typeof out === "function") return out;
  if (out && typeof out.default === "function") return out.default;
  throw new Error("the script exports no function");
}

// ---- a loop's ledger: readings and costs by run ----

// The runs of a `ledger.jsonl` that carry a reading: `readings` holds each
// run's `reading_after.value` in file order and `costs` its `cost_usd`, index
// for index (0 when the record has none). `skipped` counts the non-blank lines
// that are not a JSON object.
function parseLedger(text) {
  const out = { readings: [], costs: [], skipped: 0 };
  for (const line of String(text).split(/\r?\n/)) {
    if (line.trim() === "") continue;
    let record;
    try {
      record = JSON.parse(line);
    } catch (e) {
      out.skipped++;
      continue;
    }
    if (record === null || typeof record !== "object" || Array.isArray(record)) {
      out.skipped++;
      continue;
    }
    if (record.type !== "run") continue;
    const after = record.reading_after;
    if (!after || typeof after.value !== "number" || !Number.isFinite(after.value)) continue;
    out.readings.push(after.value);
    out.costs.push(typeof record.cost_usd === "number" && Number.isFinite(record.cost_usd) ? record.cost_usd : 0);
  }
  return out;
}

// Plotted values stay within these bounds: a larger magnitude is clamped and a
// smaller one is drawn as 0, so every number written into a chart source is
// finite and prints in plain decimal notation, and an axis never overflows.
const PLOT_MAX = 1e15;
const PLOT_MIN = 1e-12;

function fit(n) {
  if (Math.abs(n) < PLOT_MIN) return 0;
  return Math.max(-PLOT_MAX, Math.min(PLOT_MAX, n));
}

// A number written in plain notation, with six decimals or, for a magnitude
// under 0.1, five significant digits. Mermaid does not read exponent notation.
function plain(n) {
  if (n === 0) return "0";
  const digits = Math.min(30, Math.max(6, Math.ceil(-Math.log10(Math.abs(n))) + 5));
  const text = n.toFixed(digits);
  const trimmed = text.includes(".") ? text.replace(/\.?0+$/, "") : text;
  return trimmed === "-0" || trimmed === "" ? "0" : trimmed;
}

// The y-axis range of a chart: from 0 (or the lowest value when below 0) to the
// highest value, both rounded outward to a step of one power of ten of the span.
// The loop reads the extremes one value at a time, so a long series is no
// limit.
function axisRange(values) {
  let lowest = 0;
  let highest = 0;
  for (const v of values) {
    if (v < lowest) lowest = v;
    if (v > highest) highest = v;
  }
  const span = highest - lowest;
  const step = span > 0 ? Math.pow(10, Math.floor(Math.log10(span))) : 1;
  const low = Math.floor(lowest / step + 1e-9) * step;
  const high = Math.ceil(highest / step - 1e-9) * step;
  return [low, high > low ? high : low + step];
}

// The Mermaid `xychart-beta` source of one chart of a parsed ledger: kind
// "reading" plots the readings, kind "cost" the estimated cost of each run.
// Null when the ledger holds no reading.
function loopChartSource(ledger, kind) {
  if (!ledger || ledger.readings.length === 0) return null;
  let title;
  let yLabel;
  let values;
  if (kind === "reading") {
    title = "Reading after each run";
    yLabel = "Reading";
    values = ledger.readings.map(fit);
  } else if (kind === "cost") {
    title = "Estimated cost of each run";
    yLabel = "Cost per run in USD (estimate)";
    values = ledger.costs.map(fit);
  } else {
    return null;
  }
  const [low, high] = axisRange(values);
  return [
    "xychart-beta",
    `    title "${title}"`,
    `    x-axis "Run" 1 --> ${Math.max(2, ledger.readings.length)}`,
    `    y-axis "${yLabel}" ${plain(low)} --> ${plain(high)}`,
    `    line [${values.map(plain).join(", ")}]`,
  ].join("\n");
}

// The ledger beside a loop document: `ledger.jsonl` in the document's folder.
function ledgerPathFor(docPath) {
  const slash = docPath.lastIndexOf("/");
  return slash < 0 ? "ledger.jsonl" : `${docPath.slice(0, slash)}/ledger.jsonl`;
}

// Feed it the lines in order: true for a fence line and for a line inside a
// fence. A fence closes with the same character, at least as long.
function fenceTracker() {
  let open = null;
  return (line) => {
    const m = /^\s*(`{3,}|~{3,})/.exec(line);
    if (open) {
      if (m && m[1][0] === open.ch && m[1].length >= open.len && /^\s*[`~]+\s*$/.test(line)) open = null;
      return true;
    }
    if (m) {
      open = { ch: m[1][0], len: m[1].length };
      return true;
    }
    return false;
  };
}

// Table cells; a pipe inside a code span or after a backslash does not split.
function splitRow(line) {
  const body = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  const cells = [];
  let cur = "";
  for (let i = 0; i < body.length; i++) {
    const ch = body[i];
    if (ch === "`") {
      // A backtick run opens a code span only when a run of the same length
      // closes it later in the row; otherwise the backticks are plain text.
      let end = i;
      while (body[end] === "`") end++;
      const run = body.slice(i, end);
      let close = body.indexOf(run, end);
      while (close >= 0 && (body[close - 1] === "`" || body[close + run.length] === "`")) {
        close = body.indexOf(run, close + 1);
      }
      const stop = close >= 0 ? close + run.length : end;
      cur += body.slice(i, stop);
      i = stop - 1;
    } else if (ch === "|" && body[i - 1] !== "\\") {
      cells.push(cur.trim());
      cur = "";
    } else cur += ch;
  }
  cells.push(cur.trim());
  return cells;
}

function shortTitle(desc) {
  const t = desc.split(/[:;]/)[0].trim();
  return t.length > 44 ? t.slice(0, 42).trimEnd() + "..." : t;
}

// The TASK ids a `depends_on:` value names: those outside parentheses, and not
// another plan's (`PLAN-021 TASK-163`). The value ends at the next metadata key.
function dependsOf(meta) {
  const at = /(?:^|,\s*)depends_on:\s*/.exec(meta);
  if (!at) return [];
  const rest = meta.slice(at.index + at[0].length);
  const end = new RegExp(`,\\s*(?:${META_KEYS}):`, "y");
  let depth = 0;
  let outside = "";
  for (let k = 0; k < rest.length; k++) {
    const ch = rest[k];
    if (ch === "(") depth++;
    else if (ch === ")") depth = Math.max(0, depth - 1);
    else if (depth === 0) {
      end.lastIndex = k;
      if (end.test(rest)) break;
      outside += ch;
    }
  }
  const ids = [];
  for (const found of outside.match(/(?:PLAN-\d+(?:'s)?\s+)?TASK-\d+/g) || []) {
    if (found.startsWith("TASK-") && !ids.includes(found)) ids.push(found);
  }
  return ids;
}

// Every task line of a plan, in file order: {id, title, desc, wave, lane,
// done, later, status, dependsOn, line (1-based)}. Task-shaped lines inside a code fence or
// a `## Wave n elaborated` section are quotations and are left out.
function parsePlanTasks(text) {
  const lines = linesOf(text);
  const inFence = fenceTracker();
  const tasks = [];
  let h2 = "";
  let h3 = "";
  let skipping = false;
  for (let i = propertiesOf(lines).end; i < lines.length; i++) {
    const line = lines[i];
    if (inFence(line)) continue;
    const head = /^(#{1,6})\s+(.+?)\s*$/.exec(line);
    if (head) {
      if (head[1].length <= 2) {
        h2 = head[1].length === 2 ? head[2] : "";
        h3 = "";
        skipping = /^Wave\s+\d+\s+elaborated/i.test(h2);
      } else if (head[1].length === 3) h3 = head[2];
      continue;
    }
    if (skipping) continue;
    const m = /^- \[( |x|X)\] (TASK-\d+):\s*(.*)$/.exec(line);
    if (!m) continue;
    const split = new RegExp(`\\s-\\s(?=(?:${META_KEYS}):)`).exec(m[3]);
    const desc = (split ? m[3].slice(0, split.index) : m[3]).trim();
    const meta = split ? m[3].slice(split.index + 3) : "";
    const later = /^Later/i.test(h2);
    const waveMatch = later ? null : /^(?:Wave|Phase)\s+(\d+)/i.exec(h3) || /^(?:Wave|Phase)\s+(\d+)/i.exec(h2);
    const wave = waveMatch ? Number(waveMatch[1]) : null;
    tasks.push({
      id: m[2],
      title: shortTitle(desc) || m[2],
      desc,
      wave,
      lane: wave !== null ? `Wave ${wave}` : later ? "Later" : (h3 || h2 || "Tasks").replace(/\s*\((?:detailed|intent only)\)/, ""),
      done: m[1] !== " ",
      later,
      dependsOn: dependsOf(meta),
      line: i + 1,
    });
  }
  const byId = new Map(tasks.map((t) => [t.id, t]));
  for (const t of tasks) {
    const open = t.dependsOn.some((d) => byId.has(d) && !byId.get(d).done);
    t.status = t.done ? "done" : t.later ? "later" : open ? "waiting" : "ready";
  }
  return tasks;
}

// The rows of the first table whose header starts with "Choice", outside code
// fences: {choice, answer, line (1-based)}.
function parsePlanChoices(text) {
  const lines = linesOf(text);
  const inFence = fenceTracker();
  const out = [];
  let header = false;
  let rows = false;
  for (let i = propertiesOf(lines).end; i < lines.length; i++) {
    const line = lines[i];
    if (inFence(line)) {
      if (rows) break;
      header = false;
      continue;
    }
    const isRow = line.trimStart().startsWith("|");
    if (rows) {
      if (!isRow) break;
      const cells = splitRow(line);
      if (cells[0]) out.push({ choice: cells[0], answer: cells.slice(1).join(" | "), line: i + 1 });
    } else if (header) {
      header = false;
      rows = isRow && splitRow(line).every((c) => /^:?-+:?$/.test(c));
    } else if (isRow && /^choice$/i.test(splitRow(line)[0])) {
      header = true;
    }
  }
  return out;
}

const hasOwn = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);

// One `<choice>: <note>` line for each choice answered Change, in table order.
function choiceNoteLines(choices, answers) {
  const lines = [];
  const seen = new Set();
  for (const { choice } of choices) {
    if (seen.has(choice)) continue;
    seen.add(choice);
    if (!hasOwn(answers, choice) || answers[choice].state !== "change") continue;
    const note = String(answers[choice].note || "").trim().replace(/\s+/g, " ");
    lines.push(`${choice}: ${note || "(no note)"}`);
  }
  return lines;
}

// The review's note with the choice lines after it, each on its own line.
function joinChoiceNote(note, lines) {
  if (lines.length === 0) return note;
  const typed = note.trimEnd();
  return typed.trim() ? `${typed}\n${lines.join("\n")}` : lines.join("\n");
}

// ---- reading a spec: sections and decisions ----

// The decisions of a document exactly as `compass decisions` reads them: a
// `- **D-NN:** text` bullet (continuation lines indented under it) inside a
// two- or three-hash Decision/Decisions section, plain or inside a callout.
const DECISIONS_HEADING = /^(#{2,3})\s*Decisions?\b/i;
const ANY_HEADING = /^(#{1,6})\s/;
const BULLET_GRAMMARS = [
  /^\s*-\s+\*\*D-([A-Za-z0-9][A-Za-z0-9_-]*)(?:\s*\[([^\]]+)\])?[^:*]*:\*\*\s*(.*)$/,
  /^\s*-\s+\*\*D-([A-Za-z0-9][A-Za-z0-9_-]*)(?:\s*\[([^\]]+)\])?[^*]*[\u2014\u2013][^*]*\*\*\s*(.*)$/,
  /^\s*-\s+\*\*D-([A-Za-z0-9][A-Za-z0-9_-]*)(?:\s*\[([^\]]+)\])?[^:*]*:[^:*]*\*\*\s*(.*)$/,
];
const BULLET_SHAPED = /^\s*-\s+\*\*D-/;
const D_TOKEN = /\bD-[A-Za-z0-9]/;
const BOLD_ID_BULLET = /^\s*-\s+\*\*[A-Z]+[0-9]*-[A-Za-z0-9]/m;
const QUALIFIED_STEM_REF = /\b(?:SPEC|ADR|PLAN|RESEARCH)-[A-Za-z0-9_-]*[ /]D-[A-Za-z0-9_-]*/g;
const WIKILINK = /\[\[[^\]]*\]\]/g;
const DECISION_SUBHEADING = /^#{3,6}\s+(.+?)\s*$/;
const QUOTE_CHARS = /[‘’‚‛“”„‟'"`]/g;
const QUOTE_PREFIX = /^\s*>(?:\s?>)*\s?/;
const BLOCK_ID_AT_END = /(?:^|\s)\^([A-Za-z0-9-]+)\s*$/;
const INLINE_CODE_SPAN = /`[^`\n]+`/g;
const NON_TRACKABLE_TAGS = ["informational", "deferred"];

// Whether each line belongs to a fenced code block (delimiters included), and
// whether a fence never closes.
function fenceMask(lines) {
  const mask = new Array(lines.length).fill(false);
  let marker = null;
  lines.forEach((line, i) => {
    const t = line.trim();
    if (marker === null) {
      const open = /^(`{3,}|~{3,})/.exec(t);
      if (open) {
        marker = open[1];
        mask[i] = true;
      }
      return;
    }
    mask[i] = true;
    const close = /^(`{3,}|~{3,})\s*$/.exec(t);
    if (close && close[1][0] === marker[0] && close[1].length >= marker.length) marker = null;
  });
  return { mask, unterminated: marker !== null };
}

function dropBlockId(text) {
  const m = BLOCK_ID_AT_END.exec(text);
  return m ? text.slice(0, m.index).trimEnd() : text;
}

// Each decisions section: {start (1-based line of its first body line), body}.
function decisionSections(lines) {
  const sections = [];
  let i = 0;
  while (i < lines.length) {
    const head = DECISIONS_HEADING.exec(lines[i]);
    if (!head) {
      i++;
      continue;
    }
    const level = head[1].length;
    const bodyStart = i + 1;
    let j = bodyStart;
    while (j < lines.length) {
      const h = ANY_HEADING.exec(lines[j]);
      if (h && h[1].length <= level) break;
      j++;
    }
    sections.push({ start: bodyStart + 1, body: lines.slice(bodyStart, j) });
    i = j;
  }
  return sections;
}

// The decisions of one section body and the count of decision-shaped bullets
// no grammar could read.
function parseDecisionLines(body, startLine) {
  const decisions = [];
  let misses = 0;
  let discretion = false;
  let current = null;
  const flush = () => {
    if (current) {
      current.text = dropBlockId(current.text.trim());
      decisions.push(current);
      current = null;
    }
  };
  body.forEach((raw, offset) => {
    const line = raw.replace(QUOTE_PREFIX, "");
    const trimmed = line.trim();
    const sub = DECISION_SUBHEADING.exec(trimmed);
    if (sub) {
      flush();
      discretion = sub[1].replace(QUOTE_CHARS, "").trim().toLowerCase().endsWith("discretion");
      return;
    }
    let m = null;
    for (const grammar of BULLET_GRAMMARS) {
      m = grammar.exec(line);
      if (m) break;
    }
    if (m) {
      flush();
      const tags = m[2] ? m[2].split(",").map((t) => t.trim().toLowerCase()).filter(Boolean) : [];
      current = {
        id: `D-${m[1]}`,
        text: m[3] || "",
        tags,
        trackable: !discretion && !tags.some((t) => NON_TRACKABLE_TAGS.includes(t)),
        line: startLine + offset,
      };
      return;
    }
    if (BULLET_SHAPED.test(line)) {
      flush();
      misses++;
      return;
    }
    if (current && trimmed && !trimmed.startsWith("-") && (line[0] === " " || line[0] === "\t")) {
      current.text += ` ${trimmed}`;
      return;
    }
    if (!trimmed) flush();
  });
  flush();
  return { decisions, misses };
}

// {decisions: [{id, text, trackable, tags, line (1-based)}], outcome}, where
// outcome is "parsed", "none-present" or "could-not-parse".
function extractDecisions(text) {
  const all = linesOf(text);
  const { mask, unterminated } = fenceMask(all);
  const lines = all.map((line, i) => (mask[i] ? "" : line));
  const sections = decisionSections(lines);
  const withoutCode = (s) => s.replace(INLINE_CODE_SPAN, "");
  if (sections.length > 0) {
    const decisions = [];
    let misses = 0;
    const bodies = [];
    for (const { start, body } of sections) {
      const found = parseDecisionLines(body, start);
      decisions.push(...found.decisions);
      misses += found.misses;
      bodies.push(body.map((l) => l.replace(QUOTE_PREFIX, "")).join("\n"));
    }
    if (misses > 0) return { decisions, outcome: "could-not-parse" };
    if (decisions.length > 0) return { decisions, outcome: "parsed" };
    const evidence = withoutCode(bodies.join("\n"));
    const foreign = evidence.replace(WIKILINK, " ").replace(QUALIFIED_STEM_REF, " ");
    const unread = D_TOKEN.test(foreign) || BOLD_ID_BULLET.test(evidence) || unterminated;
    return { decisions: [], outcome: unread ? "could-not-parse" : "none-present" };
  }
  const evidence = withoutCode(lines.join("\n"));
  return { decisions: [], outcome: unterminated || D_TOKEN.test(evidence) ? "could-not-parse" : "none-present" };
}

// The trimmed body of the `## <name>` section (to the next heading of level
// one or two, fences skipped) and the 1-based line of its heading; "" and 0
// when the document has no such section.
function sectionOfSpec(lines, from, name) {
  const inFence = fenceTracker();
  const want = new RegExp(`^##\\s+${name}\\s*:?\\s*$`, "i");
  let start = -1;
  for (let i = from; i < lines.length; i++) {
    if (inFence(lines[i])) continue;
    const h = /^(#{1,2})\s/.exec(lines[i]);
    if (!h) continue;
    if (start >= 0) return { text: lines.slice(start + 1, i).join("\n").trim(), line: start + 1 };
    if (h[1].length === 2 && want.test(lines[i])) start = i;
  }
  return start >= 0 ? { text: lines.slice(start + 1).join("\n").trim(), line: start + 1 } : { text: "", line: 0 };
}

// {problem, desiredOutcome, problemLine, desiredOutcomeLine, decisions,
// decisionState}: the Problem and Desired Outcome as written, and the
// decisions with the outcome of reading them.
function parseSpec(text) {
  const lines = linesOf(text);
  const from = propertiesOf(lines).end;
  const problem = sectionOfSpec(lines, from, "Problem");
  const outcome = sectionOfSpec(lines, from, "Desired Outcome");
  const { decisions, outcome: decisionState } = extractDecisions(text);
  return {
    problem: problem.text,
    desiredOutcome: outcome.text,
    problemLine: problem.line,
    desiredOutcomeLine: outcome.line,
    decisions,
    decisionState,
  };
}

// One `D-NN: <note>` line for each decision answered Change with a note, in
// spec order, once per id; then the answers whose decision has left the spec.
function decisionNoteLines(decisions, answers) {
  const lines = [];
  const seen = new Set();
  for (const id of [...decisions.map((d) => d.id), ...Object.keys(answers)]) {
    if (seen.has(id)) continue;
    seen.add(id);
    if (!hasOwn(answers, id) || answers[id].state !== "change") continue;
    const note = String(answers[id].note || "").trim().replace(/\s+/g, " ");
    if (note) lines.push(`${id}: ${note}`);
  }
  return lines;
}

// ---- reading research: findings by section and confidence ----

const CONFIDENCES = ["high", "medium", "low"];

// The rows of every table whose header names a Finding column, outside code
// fences and with a numeric first cell: {n, text, conf ("high", "medium",
// "low" or ""), confNote (the confidence cell as written), grade, evidence,
// section (the nearest heading above), line (1-based)}.
function parseResearchFindings(text) {
  const lines = linesOf(text);
  const inFence = fenceTracker();
  const isSeparator = (line) => line.trimStart().startsWith("|") && splitRow(line).every((c) => /^:?-+:?$/.test(c));
  const findings = [];
  let section = "";
  let cols = null;
  let inTable = false;
  for (let i = propertiesOf(lines).end; i < lines.length; i++) {
    const line = lines[i];
    if (inFence(line)) {
      inTable = false;
      cols = null;
      continue;
    }
    const head = /^#{1,6}\s+(.+?)\s*$/.exec(line);
    if (head) {
      section = head[1];
      inTable = false;
      cols = null;
      continue;
    }
    if (!line.trimStart().startsWith("|")) {
      inTable = false;
      cols = null;
      continue;
    }
    if (!inTable) {
      if (i + 1 < lines.length && isSeparator(lines[i + 1]) && !isSeparator(line)) {
        const names = splitRow(line).map((c) => c.toLowerCase());
        const at = (re) => names.findIndex((c) => re.test(c));
        const finding = at(/^finding\b/);
        cols = finding < 0 ? null : { n: 0, finding, conf: at(/^conf/), grade: at(/^grade/), evidence: at(/^evidence/) };
        inTable = true;
      }
      continue;
    }
    if (!cols || isSeparator(line)) continue;
    const cells = splitRow(line);
    const cell = (k) => (k >= 0 && k < cells.length ? cells[k] : "");
    if (!/^\d+$/.test(cell(cols.n))) continue;
    const confNote = cell(cols.conf);
    const lead = /^(high|medium|low)\b/i.exec(confNote);
    findings.push({
      n: Number(cell(cols.n)),
      text: cell(cols.finding),
      conf: lead ? lead[1].toLowerCase() : "",
      confNote,
      grade: cell(cols.grade),
      evidence: cell(cols.evidence),
      section: section || "Findings",
      line: i + 1,
    });
  }
  return findings;
}

// [{name, high, medium, low, other, total}] by section, in order of first
// appearance; a finding with no rating counts under other.
function countFindingsBySection(findings) {
  const out = [];
  const byName = new Map();
  for (const f of findings) {
    let s = byName.get(f.section);
    if (!s) {
      s = { name: f.section, high: 0, medium: 0, low: 0, other: 0, total: 0 };
      byName.set(f.section, s);
      out.push(s);
    }
    s[CONFIDENCES.includes(f.conf) ? f.conf : "other"]++;
    s.total++;
  }
  return out;
}

// The findings whose confidence is in `confs`; one with no rating stays.
function filterFindings(findings, confs) {
  return findings.filter((f) => f.conf === "" || confs.includes(f.conf));
}

function textHash(text) {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  return `${text.length}:${h >>> 0}`;
}

// ---- the plan graph: a lane per wave, columns by dependency depth ----

const NODE_W = 172;
const NODE_H = 46;
const GAP_X = 46;
const GAP_Y = 12;
const LANE_HEAD = 26;
const LANE_GAP = 16;
const PAD = 8;
const WRAP_ROWS = 3;

// Positions for every task and the path of every dependency edge. Inside a
// lane a task sits one column right of its deepest parent in that lane, rows
// ordered by the parents' rows; a lane without dependencies wraps into short
// columns.
function layoutGraph(tasks) {
  const byId = new Map(tasks.map((t) => [t.id, t]));
  const depth = new Map();
  const depthOf = (t, seen = new Set()) => {
    if (depth.has(t.id)) return depth.get(t.id);
    if (seen.has(t.id)) return 0;
    seen.add(t.id);
    let v = 0;
    for (const d of t.dependsOn) {
      const p = byId.get(d);
      if (p && p.lane === t.lane) v = Math.max(v, depthOf(p, seen) + 1);
    }
    depth.set(t.id, v);
    return v;
  };
  tasks.forEach((t) => depthOf(t));
  const laneNames = [];
  for (const t of tasks) if (!laneNames.includes(t.lane)) laneNames.push(t.lane);
  const pos = new Map();
  const lanes = [];
  let y = PAD;
  let width = 0;
  for (const name of laneNames) {
    const members = tasks.filter((t) => t.lane === name);
    const hasEdges = members.some((t) => t.dependsOn.some((d) => byId.has(d) && byId.get(d).lane === name));
    const cols = [];
    if (hasEdges) {
      for (const t of members) (cols[depth.get(t.id)] = cols[depth.get(t.id)] || []).push(t);
    } else {
      members.forEach((t, i) => {
        const c = Math.floor(i / WRAP_ROWS);
        (cols[c] = cols[c] || []).push(t);
      });
    }
    let rows = 0;
    cols.forEach((col, c) => {
      if (!col) return;
      const rowOf = (t) => {
        const ps = t.dependsOn.map((d) => pos.get(d)).filter((p) => p && p.lane === name);
        return ps.length ? ps.reduce((s, p) => s + p.row, 0) / ps.length : 0;
      };
      col.sort((a, b) => rowOf(a) - rowOf(b) || members.indexOf(a) - members.indexOf(b));
      col.forEach((t, r) => {
        pos.set(t.id, { lane: name, row: r, x: PAD + c * (NODE_W + GAP_X), y: y + LANE_HEAD + r * (NODE_H + GAP_Y) });
      });
      rows = Math.max(rows, col.length);
    });
    const h = LANE_HEAD + rows * (NODE_H + GAP_Y);
    lanes.push({ name, y, h });
    y += h + LANE_GAP;
    width = Math.max(width, PAD * 2 + cols.length * (NODE_W + GAP_X) - GAP_X);
  }
  const edges = [];
  for (const t of tasks) {
    for (const d of t.dependsOn) {
      const a = pos.get(d);
      const b = pos.get(t.id);
      if (!a || !b) continue;
      const x1 = a.x + NODE_W;
      const y1 = a.y + NODE_H / 2;
      const x2 = b.x;
      const y2 = b.y + NODE_H / 2;
      edges.push({ from: d, to: t.id, path: `M ${x1} ${y1} C ${x1 + 22} ${y1}, ${x2 - 22} ${y2}, ${x2} ${y2}` });
    }
  }
  return { pos, lanes, edges, width: Math.max(width, 320), height: y };
}

const STATUS_LABEL = {
  done: "done",
  ready: "ready to build",
  waiting: "waiting on another task",
  later: "intent only",
};

// Text with `code`, **bold** and [[link]] marks drawn as elements.
function inline(el, text) {
  for (const p of text.split(/(`[^`]+`|\*\*[^*]+\*\*|\[\[[^\]]+\]\])/)) {
    if (!p) continue;
    if (p.startsWith("`")) el.createEl("code", { text: p.slice(1, -1) });
    else if (p.startsWith("**")) el.createEl("strong", { text: p.slice(2, -2) });
    else if (p.startsWith("[[")) el.createSpan({ cls: "compass-board-link", text: p.slice(2, -2).split("|").pop() });
    else el.appendText(p);
  }
}

// Markdown text drawn as elements: paragraphs, bullet lists, sub-headings and
// fenced code.
function prose(el, text) {
  const lines = String(text).split(/\r?\n/);
  let marker = null;
  let para = [];
  let list = null;
  let item = null;
  let code = null;
  const endPara = () => {
    if (para.length) inline(el.createDiv({ cls: "compass-prose-p" }), para.join(" "));
    para = [];
  };
  const endCode = () => {
    el.createEl("pre", { cls: "compass-prose-code" }).createEl("code", { text: code.join("\n") });
    code = null;
  };
  for (const line of lines) {
    const fence = /^(`{3,}|~{3,})(.*)$/.exec(line.trim());
    // A backtick fence's info string holds no backtick, so a line like
    // "```x``` text" is a paragraph with an inline span.
    if (marker === null && fence && !(fence[1][0] === "`" && fence[2].includes("`"))) {
      endPara();
      list = null;
      marker = fence[1];
      code = [];
      continue;
    }
    if (marker !== null) {
      if (fence && fence[2].trim() === "" && fence[1][0] === marker[0] && fence[1].length >= marker.length) {
        marker = null;
        endCode();
      } else code.push(line);
      continue;
    }
    const trimmed = line.trim();
    const heading = /^#{3,6}\s+(.+)$/.exec(trimmed);
    const bullet = /^[-*]\s+(.+)$/.exec(trimmed);
    if (!trimmed) {
      endPara();
      list = null;
    } else if (heading) {
      endPara();
      list = null;
      el.createDiv({ cls: "compass-prose-heading", text: heading[1] });
    } else if (bullet) {
      endPara();
      if (!list) list = el.createEl("ul", { cls: "compass-prose-list" });
      item = list.createEl("li");
      inline(item, bullet[1]);
    } else if (list && /^\s/.test(line)) {
      inline(item, ` ${trimmed}`);
    } else {
      list = null;
      para.push(trimmed);
    }
  }
  if (code) endCode();
  endPara();
}

// ---- reading what changed since a review ----

function changesPathFor(requestPath) {
  return requestPath.replace(/\.request\.json$/, ".changes.diff");
}

// The empty file written beside a request once this plugin has taken it up.
function seenPathFor(requestPath) {
  return requestPath.replace(/\.request\.json$/, ".seen");
}

// Headings outside the properties block and code fences, in document order:
// {title, line} with 1-based lines.
function headingsOf(text) {
  const lines = linesOf(text);
  const inFence = fenceTracker();
  const found = [];
  for (let i = propertiesOf(lines).end; i < lines.length; i++) {
    if (inFence(lines[i])) continue;
    const m = /^#{1,6}[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$/.exec(lines[i]);
    if (m) found.push({ title: m[1], line: i + 1 });
  }
  return found;
}

// The path a `---` or `+++` header line names, without git's a/ or b/ prefix,
// its quoting and the tab that ends the line when the name holds a space;
// null for /dev/null.
function diffHeaderPath(line) {
  let name = line.slice(4).replace(/\t.*$/, "");
  if (/^".*"$/.test(name)) name = name.slice(1, -1).replace(/\\(["\\])/g, "$1");
  return name === "/dev/null" ? null : name.replace(/^[ab]\//, "");
}

function pathEndsWith(full, tail) {
  return full === tail || full.endsWith(`/${tail}`);
}

// The unified diff's hunks for the one file whose path ends in `docPath` on a
// folder boundary, the shortest such path when several files end that way (a
// deeper folder holds a file of the same name): [{newStart, newCount, items: [{kind: "ctx"|"del"|"add",
// text}]}]. A hunk's body is read by the line counts of its header, so a
// removed line that begins with "--" or an added one that begins with "++" is
// a row, not a file header.
function diffHunksOf(diffText, docPath) {
  const hunks = [];
  let oldPath = null;
  let wanted = false;
  let wantedPath = null;
  let hunk = null;
  let oldLeft = 0;
  let newLeft = 0;
  for (const raw of String(diffText).split(/\r?\n/)) {
    if (oldLeft > 0 || newLeft > 0) {
      if (raw[0] === "\\") continue;
      const kind = raw[0] === "+" ? "add" : raw[0] === "-" ? "del" : "ctx";
      if (kind !== "add") oldLeft--;
      if (kind !== "del") newLeft--;
      if (wanted) hunk.items.push({ kind, text: raw.slice(1) });
      continue;
    }
    if (raw.startsWith("diff --git ")) {
      wanted = false;
      oldPath = null;
    } else if (raw.startsWith("--- ")) {
      oldPath = diffHeaderPath(raw);
    } else if (raw.startsWith("+++ ")) {
      const name = diffHeaderPath(raw) || oldPath;
      wanted = name !== null && pathEndsWith(name, docPath);
      wantedPath = name;
    } else {
      const m = /^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/.exec(raw);
      if (!m) continue;
      oldLeft = m[1] === undefined ? 1 : Number(m[1]);
      newLeft = m[3] === undefined ? 1 : Number(m[3]);
      if (wanted) {
        hunk = { path: wantedPath, newStart: Number(m[2]), newCount: newLeft, items: [] };
        hunks.push(hunk);
      }
    }
  }
  const shortest = Math.min(...hunks.map((h) => h.path.length));
  return hunks.filter((h) => h.path.length === shortest);
}

// The words of two lines that differ: [{text, changed}] for each side, the
// texts of one side joining back to its line. Words are split at spaces, table
// pipes and punctuation; the spaces are parts too.
function wordDiff(a, b) {
  const tokens = (s) => s.split(/(\s+|[|,.;:()`[\]*])/).filter((x) => x !== "");
  const A = tokens(a);
  const B = tokens(b);
  if (A.length * B.length > 160000) return { a: [{ text: a, changed: true }], b: [{ text: b, changed: true }] };
  const L = Array.from({ length: A.length + 1 }, () => new Array(B.length + 1).fill(0));
  for (let i = A.length - 1; i >= 0; i--) {
    for (let j = B.length - 1; j >= 0; j--) {
      L[i][j] = A[i] === B[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
    }
  }
  const left = [];
  const right = [];
  let i = 0;
  let j = 0;
  while (i < A.length && j < B.length) {
    if (A[i] === B[j]) {
      left.push({ text: A[i++], changed: false });
      right.push({ text: B[j++], changed: false });
    } else if (L[i + 1][j] >= L[i][j + 1]) left.push({ text: A[i++], changed: true });
    else right.push({ text: B[j++], changed: true });
  }
  while (i < A.length) left.push({ text: A[i++], changed: true });
  while (j < B.length) right.push({ text: B[j++], changed: true });
  const merge = (parts) => {
    const out = [];
    for (const p of parts) {
      const last = out[out.length - 1];
      if (last && last.changed === p.changed) last.text += p.text;
      else out.push({ ...p });
    }
    return out;
  };
  return { a: merge(left), b: merge(right) };
}

// A hunk's items as rows [{kind, parts: [{text, changed}]}]: the removed and
// added lines of one change are paired in order and carry their changed words.
function changeRows(items) {
  const whole = (kind, text) => ({ kind, parts: [{ text, changed: false }] });
  const rows = [];
  for (let i = 0; i < items.length; i++) {
    if (items[i].kind === "ctx") {
      rows.push(whole("ctx", items[i].text));
      continue;
    }
    let j = i;
    while (j < items.length && items[j].kind === "del") j++;
    let k = j;
    while (k < items.length && items[k].kind === "add") k++;
    const dels = items.slice(i, j);
    const adds = items.slice(j, k);
    dels.forEach((d, n) => rows.push(adds[n] ? { kind: "del", parts: wordDiff(d.text, adds[n].text).a } : whole("del", d.text)));
    adds.forEach((a, n) => rows.push(dels[n] ? { kind: "add", parts: wordDiff(dels[n].text, a.text).b } : whole("add", a.text)));
    i = k - 1;
  }
  return rows;
}

// The changes a diff holds for the document `docText` (at `docPath` in the
// vault), grouped under the heading above the first changed line of each
// hunk: [{heading, line, hunks: [{line, rows}]}] in document order. `heading`
// and `line` are null for changes above the first heading; a hunk's `line` is
// its first changed line in the new text (1-based). A removed line lies in the
// section it was removed from.
function parseChanges(diffText, docText, docPath) {
  const headings = headingsOf(docText);
  const total = Math.max(1, linesOf(docText).length);
  const groups = new Map();
  for (const hunk of diffHunksOf(diffText, docPath)) {
    const first = hunk.items.findIndex((it) => it.kind !== "ctx");
    if (first < 0) continue;
    const at = (hunk.newCount === 0 ? hunk.newStart + 1 : hunk.newStart) + first;
    const end = hunk.items.findIndex((it, i) => i > first && it.kind === "ctx");
    const change = hunk.items.slice(first, end < 0 ? undefined : end);
    const inSection = change.some((it) => it.kind === "add") ? at : at - 1;
    let heading = null;
    for (const h of headings) if (h.line <= inSection) heading = h;
    const key = heading ? heading.line : 0;
    if (!groups.has(key)) groups.set(key, { heading: heading ? heading.title : null, line: heading ? heading.line : null, hunks: [] });
    groups.get(key).hunks.push({ line: Math.max(1, Math.min(at, total)), rows: changeRows(hunk.items) });
  }
  return [...groups.entries()].sort((x, y) => x[0] - y[0]).map(([, group]) => group);
}

// ---- where a spec stands: spec, research, plan, build, validate ----

const APPROVED = ["approved", "active", "done"];
const PIPE_NEXT_SHOWN = 6;
const READ_BATCH = 4;

// The link targets of a document's `depends_on` property, whether written
// inline (`[a, b]`) or as a block list: each target without `#heading`,
// `|alias` and `.md`.
function dependsLinksOf(text) {
  const lines = linesOf(text);
  const { end } = propertiesOf(lines);
  if (end === 0) return [];
  const block = lines.slice(1, end - 1);
  const at = block.findIndex((l) => /^depends_on:/.test(l));
  if (at < 0) return [];
  let value = block[at].replace(/^depends_on:/, "");
  for (let i = at + 1; i < block.length && /^(\s+|-\s)/.test(block[i]); i++) value += "\n" + block[i];
  const targets = [];
  for (const m of value.matchAll(/\[\[([^\]]+)\]\]/g)) {
    targets.push(m[1].split("|")[0].split("#")[0].trim().replace(/\.md$/, ""));
  }
  return targets;
}

// A path as links name it: without `.md`, a folder spec (`<folder>/index.md`)
// by its folder.
function specIdentity(path) {
  return path.replace(/\.md$/, "").replace(/(^|\/)index$/, "");
}

// True when a link target names the spec: the two paths are equal, or the
// spec's path ends with the link on a folder boundary. A bare `index` names no
// spec, and a link longer than the spec's path names another document.
function linkNamesSpec(target, specPath) {
  const link = specIdentity(target);
  const spec = specIdentity(specPath);
  if (!link || !spec) return false;
  return link === spec || spec.endsWith(`/${link}`);
}

// The strip of one spec: {stages, waits, next, plans, research}. `docs` is
// [{path, text}], every markdown document of the vault. The plans and research
// documents whose `depends_on` links the spec are the sources of the stages;
// the first linked plan gives the plan, build and validate stages and the
// tasks that run next.
function pipelineFor(specPath, docs) {
  const specDoc = docs.find((d) => d.path === specPath);
  const specStatus = specDoc ? propertiesOf(linesOf(specDoc.text)).props.status || "" : "";
  const plans = [];
  const research = [];
  const planTasks = [];
  for (const doc of docs) {
    if (doc.path === specPath) continue;
    const { props } = propertiesOf(linesOf(doc.text));
    if (props.type !== "plan" && props.type !== "research") continue;
    if (!dependsLinksOf(doc.text).some((target) => linkNamesSpec(target, specPath))) continue;
    if (props.type === "research") {
      research.push({ path: doc.path, status: props.status || "" });
      continue;
    }
    const tasks = parsePlanTasks(doc.text);
    const done = tasks.filter((t) => t.done).length;
    const id = /PLAN-\d+/.exec(baseName(doc.path));
    plans.push({
      path: doc.path,
      id: id ? id[0] : baseName(doc.path).replace(/\.md$/, ""),
      status: props.status || "",
      done,
      open: tasks.length - done,
    });
    planTasks.push(tasks);
  }

  const specOk = APPROVED.includes(specStatus);
  const stages = [
    {
      key: "spec",
      name: "Spec",
      state: specOk ? "done" : "waiting",
      line: specOk ? specStatus : `${specStatus || "draft"}: waits for your approval`,
      path: specPath,
    },
  ];
  const waits = [];
  if (!specOk) waits.push({ text: "Approve the spec", path: specPath });
  let next = [];
  if (plans.length > 0 || research.length > 0) {
    const finished = research.filter((r) => ["complete", "approved", "done"].includes(r.status)).length;
    stages.push({
      key: "research",
      name: "Research",
      state: research.length === 0 ? "none" : finished === research.length ? "done" : "current",
      line: research.length === 0 ? "none written" : `${plural(research.length, "document")}, ${finished} complete`,
      path: research.length > 0 ? research[0].path : null,
    });
    const plan = plans[0];
    const planOk = !!plan && APPROVED.includes(plan.status);
    const total = plan ? plan.done + plan.open : 0;
    const buildDone = planOk && total > 0 && plan.open === 0;
    stages.push({
      key: "plan",
      name: "Plan",
      state: !plan ? "todo" : planOk ? "done" : "waiting",
      line: !plan
        ? "not written"
        : planOk
          ? `${plan.id} ${plan.status}, ${plural(total, "task")}`
          : `${plan.id} ${plan.status || "draft"}: waits for your approval`,
      path: plan ? plan.path : null,
    });
    stages.push({
      key: "build",
      name: "Build",
      state: !planOk ? "todo" : buildDone ? "done" : plan.done > 0 ? "current" : "ready",
      line: planOk ? `${plan.done} of ${total} tasks done` : "not started",
      path: plan ? plan.path : null,
    });
    stages.push({
      key: "validate",
      name: "Validate",
      state: buildDone ? "ready" : "todo",
      line: buildDone ? "ready to check" : "after the build",
      path: null,
    });
    if (plan && !planOk) waits.push({ text: `Approve ${plan.id}`, path: plan.path });
    if (plan) {
      next = planTasks[0]
        .filter((t) => t.status === "ready")
        .map((t) => ({ id: t.id, title: t.title, line: t.line, path: plan.path }));
    }
  }
  return { stages, waits, next, plans, research };
}

// ---- the page beside its record ----
//
// A listed `.html` page (a deck built from the record beside it) is drawn in a
// `srcdoc` frame that runs scripts without same-origin access. The frame holds
// the page, the note layer (`notes.js` in the plugin folder) with its widgets
// and character, the state of the page's notes file and a small script that
// measures the page for the layer.
// The layer and the add-on talk through `postMessage`; the add-on writes each
// note into `<id>.notes.<i>.json` beside the request, where `compass review`
// reads it, and each send into `<id>.send.<n>.json`.

const NOTES_LAYER_FILE = "notes.js";
const WIDGETS_FILE = "widgets/index.js";
const CHARACTER_FILE = "character.js";
const MACHINE_FILE = "machine.js";
const MACHINE_TABLE = /\/\/ MACHINE begin\s*const MACHINE = ([\s\S]*?);\s*\/\/ MACHINE end/;
const PAGE_BACKGROUND = "#12161c";
const PAGE_SANDBOX = "allow-scripts";
// How long a page is waited for to tell the field that has the cursor.
const FIELD_WAIT_MS = 500;
// How long a write of a page that failed waits before it is made again: twice as long each time, up to a limit.
const WRITE_WAIT_MS = 1000;
const WRITE_LONGEST_WAIT_MS = 30000;
const NOTES_LOCK_WAIT_MS = 30000;
const NOTES_LOCK_STALE_MS = 30000;
const NOTES_LOCK_POLL_MS = 20;
// Waits (ms) before each new try of a rename the file system refuses.
const NOTES_RENAME_RETRY_MS = [0, 20, 50, 100, 200, 400];
const NOTES_READ_TRIES = 5;
const NOTES_READ_RETRY_MS = 20;

function isPagePath(path) {
  return /\.html?$/i.test(path);
}

function isPlain(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function notesPathFor(requestPath, i) {
  return requestPath.replace(/\.request\.json$/, `.notes.${i}.json`);
}

function sendStemFor(requestPath) {
  return requestPath.replace(/\.request\.json$/, ".send.");
}

// The notes file's text as an object, or null when it is not whole JSON or holds no notes list.
function parseNotesBody(text) {
  const body = parseObject(text);
  return body !== null && Array.isArray(body.notes) ? body : null;
}

// The document position of each step of the review's tour, [] when the body holds none.
function tourPlanOf(body) {
  const plan = body && body.tour_plan;
  return Array.isArray(plan) && plan.every((d) => Number.isInteger(d) && d >= 0) ? plan : [];
}

// What tells one stored tour from another: its steps and its plan.
function tourKey(body) {
  return JSON.stringify([body && Array.isArray(body.tour) ? body.tour : [], tourPlanOf(body)]);
}

function heldWidgets(body) {
  if (!isPlain(body.widgets)) return [];
  const entries = Object.values(body.widgets).filter((e) => isPlain(e) && isPlain(e.record));
  entries.sort((a, b) => String(a.at || "").localeCompare(String(b.at || "")));
  return entries.map((e) => e.record);
}

function widgetKey(record) {
  return JSON.stringify([record.type, record.id]);
}

function unescapeAttribute(value) {
  return value
    .replace(/&#x([0-9a-f]+);/gi, (_, hex) => String.fromCodePoint(parseInt(hex, 16)))
    .replace(/&#(\d+);/g, (_, dec) => String.fromCodePoint(parseInt(dec, 10)))
    .replace(/&quot;/g, '"')
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&");
}

// The choice every question offers, and only its text explains.
const OTHER_CHOICE = "other";
// The answer of a marked guess is named `<card id>.g<number>`.
const GUESS_ANSWER_ID = /\.g\d+$/;

function isOtherChoice(word) {
  return typeof word === "string" && word.trim().toLowerCase() === OTHER_CHOICE;
}

// Answer id -> { about: the fieldset's `data-about`, choices: its radio values, and Other for a question }.
function pageAnswerFields(pageText) {
  const fields = new Map();
  for (const tag of pageText.matchAll(/<fieldset\b[^>]*>/gi)) {
    const id = /\bdata-answer-id="([^"]*)"/.exec(tag[0]);
    if (!id) continue;
    const words = /\bdata-about="([^"]*)"/.exec(tag[0]);
    const start = tag.index + tag[0].length;
    const close = pageText.indexOf("</fieldset", start);
    const inside = pageText.slice(start, close >= 0 ? close : pageText.length);
    const choices = [];
    for (const input of inside.matchAll(/<input\b[^>]*>/gi)) {
      const value = /\bvalue="([^"]*)"/.exec(input[0]);
      if (/\btype="radio"/i.test(input[0]) && value) choices.push(unescapeAttribute(value[1]));
    }
    const answerId = unescapeAttribute(id[1]);
    if (!GUESS_ANSWER_ID.test(answerId) && !choices.includes(OTHER_CHOICE)) choices.push(OTHER_CHOICE);
    fields.set(answerId, { about: words ? unescapeAttribute(words[1]) : "", choices });
  }
  return fields;
}

// Whether a stored answer holds a choice or a text; Other holds one only with its text.
function answerGiven(answer) {
  if (!isPlain(answer)) return false;
  const written = typeof answer.text === "string" && answer.text.trim() !== "";
  if (isOtherChoice(answer.choice)) return written;
  return (typeof answer.choice === "string" && answer.choice.trim() !== "" && answer.choice !== "-") || written;
}

// The ids of the questions of a page that `answers` (a notes file's `answers`) leaves without an answer, in page order.
function openQuestionIds(fields, answers) {
  const held = isPlain(answers) ? answers : {};
  return [...fields.keys()].filter((id) => !answerGiven(held[id]));
}

function openQuestionWords(count) {
  return count === 1 ? "Answer the 1 open question first." : `Answer the ${count} open questions first.`;
}

function parseObject(text) {
  try {
    const body = JSON.parse(text);
    return isPlain(body) ? body : null;
  } catch (e) {
    return null;
  }
}

const ZONELESS_TIME = /^\d{4}-\d{2}-\d{2}[Tt ]+\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/;

function messageKey(message) {
  return `${message.author}\u0000${message.at}`;
}

// The union of message lists in time order; a message already held (same author
// and time) is kept as first seen, and messages of one time keep their order.
function unionMessages(...lists) {
  const seen = new Set();
  const merged = [];
  for (const list of lists) {
    for (const message of Array.isArray(list) ? list : []) {
      if (!isPlain(message) || seen.has(messageKey(message))) continue;
      seen.add(messageKey(message));
      merged.push(message);
    }
  }
  const time = (m) => {
    if (typeof m.at !== "string") return null;
    const t = Date.parse(ZONELESS_TIME.test(m.at) ? `${m.at.replace(/[Tt ]+/, "T")}Z` : m.at);
    return Number.isNaN(t) ? null : t;
  };
  return merged
    .map((message, i) => ({ message, i }))
    .sort((a, b) => {
      const ta = time(a.message);
      const tb = time(b.message);
      if (ta === tb) return a.i - b.i;
      if (ta === null) return -1;
      if (tb === null) return 1;
      return ta - tb;
    })
    .map((x) => x.message);
}

// The notes of the file with the page's notes applied: a note keeps every field
// the file holds (a proposal, fields added by a newer writer), takes the page's
// values for the fields the page changed since the copy in `bases` (all of them
// for a note with no copy), keeps every message of both less those either side's
// `removed` names and, once deleted, stays deleted.
function cloneJson(value) {
  return JSON.parse(JSON.stringify(value));
}

// The { author, at } entries of the notes' `removed` lists (the messages the human
// deleted from a note), each once, in the order first met.
function removedOf(...notes) {
  const seen = new Set();
  const found = [];
  for (const note of notes) {
    for (const entry of isPlain(note) && Array.isArray(note.removed) ? note.removed : []) {
      if (!isPlain(entry) || typeof entry.author !== "string" || entry.author === "" || typeof entry.at !== "string" || entry.at === "") continue;
      const key = messageKey(entry);
      if (seen.has(key)) continue;
      seen.add(key);
      found.push({ author: entry.author, at: entry.at });
    }
  }
  return found;
}

// `messages` less each one whose author and time `removed` names.
function withoutRemoved(messages, removed) {
  const gone = new Set(removed.map(messageKey));
  return messages.filter((m) => !(isPlain(m) && gone.has(messageKey(m))));
}

// The key of a note's earliest message that `removed` does not name, null for a note with none.
function firstKey(note, removed) {
  const first = withoutRemoved(unionMessages(note.messages), removed)[0];
  return first ? messageKey(first) : null;
}

// Whether `note` (from a page) and `have` (from the file) are one note: the same
// first message that neither deleted, or, when one of them has none yet, the same
// card and quote.
function sameNote(have, note) {
  const removed = removedOf(have, note);
  const a = firstKey(have, removed);
  const b = firstKey(note, removed);
  if (a !== null && b !== null) return a === b;
  const spot = (n) => {
    const anchor = isPlain(n.anchor) ? n.anchor : {};
    return JSON.stringify([anchor.card_id, anchor.quote]);
  };
  return spot(have) === spot(note);
}

// The id `n<k>` one past the highest number among `taken`.
function freshNoteId(taken) {
  let top = 0;
  for (const id of taken) {
    const hit = /^n(\d+)$/.exec(id);
    if (hit) top = Math.max(top, Number(hit[1]));
  }
  return `n${top + 1}`;
}

// The notes of `fileNotes` as a frame whose renamed notes are `idMap` (the
// frame's id -> the file's id) knows them: a note of the file under a renamed id
// is given the frame's id, and a note of the file that holds an id the frame uses
// for another note is left out.
function notesForFrame(idMap, fileNotes) {
  if (idMap.size === 0) return fileNotes;
  const back = new Map([...idMap].map(([frameId, fileId]) => [fileId, frameId]));
  return fileNotes
    .filter((n) => !isPlain(n) || back.has(n.id) || !idMap.has(n.id))
    .map((n) => (isPlain(n) && back.has(n.id) ? { ...n, id: back.get(n.id) } : n));
}

// Whether two notes have the same first message that neither deleted.
function shareWords(have, note) {
  const removed = removedOf(have, note);
  const first = firstKey(have, removed);
  return first !== null && first === firstKey(note, removed);
}

// Whether a file's note `have` holds no message and marks what a page's note
// marks: the whole anchor but `spot`, which the page works out at each save. A
// deleted one is no mark of a note that is not deleted.
function sameEmptyMark(have, note) {
  const mark = (n) => ({ ...(isPlain(n.anchor) ? n.anchor : {}), spot: null });
  return firstKey(have, removedOf(have, note)) === null && sameJson(mark(have), mark(note)) &&
    (note.deleted === true || have.deleted !== true);
}

// The id of the first note of `held` (file id -> note) that is a page's note by the
// first of `rules` that finds one, or null. Ids in `used` are left out.
function findStored(note, held, used, rules) {
  for (const isSame of rules) {
    for (const [id, have] of held) if (!used.has(id) && isSame(have, note)) return id;
  }
  return null;
}

// Whether a page's note with no id of its own in the file is stored under the id
// the page gave it: the id is not in `given`, those of the page's other notes, and
// `held` has no note there, or this one. With `loaded` a note there is this one when
// the frame was loaded with it or its first message is the same. Without, one that is
// this one by its card and quote alone gives way to one with this note's words.
function keepsId(note, held, given, loaded) {
  if (given.has(note.id)) return false;
  const have = held.get(note.id);
  if (have && loaded) return loaded.has(note.id) || shareWords(have, note);
  return !have || shareWords(have, note) || (sameNote(have, note) && findStored(note, held, given, [shareWords]) === null);
}

// What the add-on knows of one load of a page: the ids of the notes it was loaded with
// (`loaded`), the frame's id -> the file's id of each note made in it (`idMap`), the copy
// of each note last saved (`base`), its notes as last posted (`posted`) and the half typed
// texts it was loaded with or posted (`drafts`, the frame's id -> a set of texts). `writes`
// holds, for each thing the page writes, its newest write until that is stored:
// { work, tries, failed, timer }.
function newLoad() {
  return { loaded: new Set(), idMap: new Map(), base: new Map(), posted: [], drafts: new Map(), writes: new Map() };
}

function keepDraft(load, note, text) {
  if (typeof text !== "string" || text === "") return;
  if (!load.drafts.has(note)) load.drafts.set(note, new Set());
  load.drafts.get(note).add(text);
}

// Notes a frame sends under the file's ids. A note that does not keep its id (two
// frames number their notes alike) gets the id the file holds it under, else a fresh
// one, kept in `idMap` for the frame's later messages. Returns the notes and, per
// file id, the copy the frame last sent.
//
// `frame.loaded` holds the ids of the notes the frame was loaded with. Such a frame
// is known by them and by `idMap`, which gains every note made in it: any other note
// is not in the file, unless one there has its first message. With no `loaded`, a
// note is told by its words and its place, and `idMap` gains the notes stored under
// another id.
function claimNoteIds(frame, notes, fileNotes) {
  const held = new Map(fileNotes.filter((n) => isPlain(n) && typeof n.id === "string").map((n) => [n.id, n]));
  const given = new Set(frame.idMap.values());
  const taken = new Set([...held.keys(), ...given, ...notes.map((n) => n.id)]);
  const kept = new Set(notes.filter((n) => !frame.idMap.has(n.id) && keepsId(n, held, given, frame.loaded)).map((n) => n.id));
  const used = new Set([...given, ...kept]);
  const rules = frame.loaded ? [shareWords] : [shareWords, sameEmptyMark];
  const bases = new Map();
  const claimed = notes.map((n) => {
    let id = frame.idMap.get(n.id) || n.id;
    if (!frame.idMap.has(n.id) && !kept.has(n.id)) {
      id = findStored(n, held, used, rules) || freshNoteId(taken);
      taken.add(id);
      used.add(id);
      frame.idMap.set(n.id, id);
    } else if (frame.loaded && !frame.loaded.has(n.id)) frame.idMap.set(n.id, id);
    bases.set(id, frame.base.get(n.id));
    return id === n.id ? n : { ...n, id };
  });
  return { claimed, bases };
}

const NOT_SENT = "the notes of this send are not saved, so it was not sent";

// Whether the note a frame calls `id` is one it posted (`posted`, its notes as last
// posted) and no save of the frame stored: a note under that id in the file is then
// another frame's.
function isUnsaved(frame, id, posted) {
  return !frame.idMap.has(id) && !frame.loaded.has(id) && posted.some((n) => n.id === id);
}

// Whether the file's note `have` is there and holds every message of the frame's copy
// `note`, when it has one; one the file's note names in `removed` counts as held.
function holdsWords(have, note) {
  if (!have || !note) return !!have;
  const list = (value) => (Array.isArray(value) ? value.filter(isPlain) : []);
  const held = new Set([...list(have.messages), ...list(have.removed)].map(messageKey));
  return list(note.messages).every((m) => held.has(messageKey(m)));
}

// The file's id of the note a frame calls `id`. A note no save of the frame stored is
// claimed as a save claims it, and added to `body` when no note there is it.
function nameNote(frame, body, id, posted) {
  if (!isUnsaved(frame, id, posted)) return frame.idMap.get(id) || id;
  const [note] = claimNoteIds(frame, posted.filter((n) => n.id === id).slice(0, 1), body.notes).claimed;
  if (!body.notes.some((n) => isPlain(n) && n.id === note.id)) body.notes = [...body.notes, note];
  return note.id;
}

function sameJson(a, b) {
  if (Array.isArray(a) || Array.isArray(b)) {
    return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((v, i) => sameJson(v, b[i]));
  }
  if (a instanceof Date && b instanceof Date) return Object.is(a.getTime(), b.getTime());
  const plain = (v) => isPlain(v) && (Object.getPrototypeOf(v) === Object.prototype || Object.getPrototypeOf(v) === null);
  if (plain(a) && plain(b)) {
    const keys = Object.keys(a);
    return keys.length === Object.keys(b).length && keys.every((k) => Object.prototype.hasOwnProperty.call(b, k) && sameJson(a[k], b[k]));
  }
  return Object.is(a, b);
}

// Whether two values of the field `key` of a note are one to the person: an anchor is, whatever
// slide and spot the page worked out for it.
function sameValue(key, one, other) {
  const place = (value) => (key === "anchor" && isPlain(value) ? { ...value, slide_id: null, spot: null } : value);
  return sameJson(place(one), place(other));
}

// Whether two values of one part of a notes file are one to the person: a missing or
// empty one is as good as none, and an anchor is the same as in `sameValue`.
function samePart(one, other) {
  const plain = (value) => (value === undefined || value === "" || value === false ? null
    : isPlain(value) && "card_id" in value ? { ...value, slide_id: null, spot: null } : value);
  return sameJson(plain(one), plain(other));
}

function mergeNotes(fileNotes, pageNotes, bases) {
  const out = Array.isArray(fileNotes) ? fileNotes.slice() : [];
  const at = new Map();
  out.forEach((n, i) => {
    if (isPlain(n) && typeof n.id === "string") at.set(n.id, i);
  });
  for (const note of pageNotes) {
    if (!at.has(note.id)) {
      at.set(note.id, out.length);
      out.push(note);
      continue;
    }
    const have = out[at.get(note.id)];
    const base = bases && bases.get(note.id);
    const changed = {};
    for (const key of Object.keys(note)) {
      if (!base || !sameValue(key, note[key], base[key])) changed[key] = note[key];
    }
    if (isPlain(note.anchor) && isPlain(have.anchor) && sameValue("anchor", have.anchor, note.anchor)) changed.anchor = note.anchor;
    const removed = removedOf(have, note);
    const one = {
      ...have,
      ...changed,
      deleted: have.deleted === true || note.deleted === true,
      messages: withoutRemoved(unionMessages(have.messages, note.messages), removed),
    };
    if (removed.length) one.removed = removed;
    out[at.get(note.id)] = one;
  }
  return out;
}

// Whether `whole` (a notes file as read back) holds every note of `notes` with every one of its
// messages; a message the file's note names in `removed` counts as held.
function holdsNotes(whole, notes) {
  return notes.every((n) => {
    const got = whole.notes.find((x) => isPlain(x) && x.id === n.id);
    if (!got) return false;
    const held = new Set((Array.isArray(got.messages) ? got.messages : []).filter(isPlain).map(messageKey));
    for (const entry of removedOf(got)) held.add(messageKey(entry));
    return (Array.isArray(n.messages) ? n.messages : []).every((m) => !isPlain(m) || held.has(messageKey(m)));
  });
}

// Whether `fileNotes` holds a note, or a message of one, that `pageNotes` lacks.
function holdsMoreThan(fileNotes, pageNotes) {
  return fileNotes.some((n) => {
    if (!isPlain(n)) return false;
    const there = pageNotes.find((p) => p.id === n.id);
    if (!there) return true;
    const known = new Set((Array.isArray(there.messages) ? there.messages : []).filter(isPlain).map(messageKey));
    return (Array.isArray(n.messages) ? n.messages : []).some((m) => isPlain(m) && !known.has(messageKey(m)));
  });
}

// JSON that sits safely inside a script element: no `<`, `>` or `&` can end the element or open a comment.
function jsonForScript(value) {
  return JSON.stringify(value).replace(/[<>&\u2028\u2029]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, "0")}`);
}

function scriptSafe(source) {
  return source.replace(/<\/(script)/gi, "<\\/$1").replace(/<!--/g, "<\\!--");
}

// Runs in the frame as its own source text (`toString()`), so it reads nothing from this file's scope.
function bootInFrame() {
  if (!window.CompassNotes || typeof window.CompassNotes.boot !== "function") return;
  let endTyping = null;
  let leaving = null;
  const tell = function (message) {
    try {
      parent.postMessage(message, "*");
    } catch (e) {
      /* a frame with no parent has no host to tell */
    }
  };
  // Once the page has told its field it is about to go: it takes no input for a moment, which would go with it.
  const tellField = function () {
    clearTimeout(leaving);
    leaving = setTimeout(function () { leaving = null; }, 1000);
    tell({ type: "field", field: layer && layer.heldField ? layer.heldField() : null });
  };
  const layer = CompassNotes.boot({
    ackFinished: true,
    post: function (message) {
      tell(message);
      if (message && message.type === "send" && endTyping) endTyping();
    },
    listen: function (handler) {
      window.addEventListener("message", function (event) {
        if (event.source !== parent || !event.data || typeof event.data !== "object") return;
        if (event.data.type === "field-ask") tellField();
        else if (event.data.type === "field-stay") {
          clearTimeout(leaving);
          leaving = null;
        }
        else handler(event.data);
      });
    },
  });
  if (!window.CompassNotes.watchTyping) return;
  endTyping = CompassNotes.watchTyping(document, function (on) {
    tell({ type: "typing", on: on });
  });
  for (const type of ["keydown", "beforeinput", "paste", "drop", "pointerdown", "mousedown", "click"]) {
    window.addEventListener(type, function (event) {
      if (leaving === null) return;
      event.preventDefault();
      event.stopImmediatePropagation();
    }, true);
  }
}

// `text` with every comment and every script, style, textarea and title element
// blanked to spaces of the same length, so a tag named inside one is not found.
function maskInert(text) {
  const blank = (m) => m.replace(/[^\n]/g, " ");
  return text.replace(/<!--[\s\S]*?(?:-->|$)|<(script|style|textarea|title)\b[^>]*>[\s\S]*?(?:<\/\1\s*>|$)/gi, blank);
}

// Whether a process with the id `pid` runs now.
function processRuns(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (e) {
    return e.code === "EPERM";
  }
}

// What `machine.js` reads files through, over a vault adapter.
function machineFiles(adapter) {
  return {
    read: (path) => adapter.read(path),
    list: async (folder) => (await adapter.list(folder)).files,
    mtime: async (path) => {
      try {
        const stat = typeof adapter.stat === "function" ? await adapter.stat(path) : null;
        return stat && typeof stat.mtime === "number" ? stat.mtime : null;
      } catch (e) {
        return null;
      }
    },
    alive: processRuns,
  };
}

// Why the text of `machine.js` holds no usable table, or null when it holds one:
// the JSON between its MACHINE markers parses to an object with parts, states
// and events.
function machineTableError(text) {
  const marked = MACHINE_TABLE.exec(String(text));
  if (!marked) return `${MACHINE_FILE} holds no table between its MACHINE markers`;
  let table;
  try {
    table = JSON.parse(marked[1]);
  } catch (e) {
    return `the table in ${MACHINE_FILE} is not valid JSON: ${e.message}`;
  }
  if (!isPlain(table) || !isPlain(table.parts) || !Array.isArray(table.states) || !Array.isArray(table.events)) {
    return `the table in ${MACHINE_FILE} lacks its parts, states or events`;
  }
  return null;
}

// The script that puts an error banner at the top of the page when the review
// state list did not load (`message`) or when the loaded list reports
// problems of its own.
function machineGuardSource(message) {
  return `(function (message) {
  var error = message || (self.CompassMachine ? self.CompassMachine.error : "the review state list did not load");
  if (!error) return;
  function show() {
    var box = document.createElement("div");
    box.className = "compass-machine-error";
    box.setAttribute("role", "alert");
    box.style.cssText = "position:fixed;left:0;right:0;top:0;z-index:2147483647;padding:8px 12px;background:#7a1f1f;color:#fff;font:13px/1.4 system-ui,sans-serif";
    box.textContent = "The review state list cannot be used: " + error;
    (document.body || document.documentElement).appendChild(box);
  }
  if (document.body) show(); else document.addEventListener("DOMContentLoaded", show);
})(${JSON.stringify(message || null)});`;
}

// Keeps an address that is only a fragment on the page itself: under a base
// that names a file, a link or a history change would take it there.
function keepFragmentsInPage() {
  ["pushState", "replaceState"].forEach(function (name) {
    var made = history[name];
    history[name] = function (state, title, url) {
      if (typeof url === "string" && url.charAt(0) === "#") url = location.href.split("#")[0] + url;
      return made.call(history, state, title, url);
    };
  });
  window.addEventListener("click", function (event) {
    if (event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    var link = event.target && event.target.closest ? event.target.closest("a[href]") : null;
    var href = link && link.getAttribute("href");
    if (!href || href.charAt(0) !== "#" || (link.getAttribute("target") || "_self") !== "_self") return;
    event.preventDefault();
    location.hash = href;
  });
}

// The text of the frame: `pageText` with a dark background rule at the top of
// its head, so the frame never shows white while it loads, and the state, the
// layer and the call that boots it before its last closing body tag.
// `baseAddress`, the address of the page file, is what the page's relative
// addresses resolve against; a page that sets a base of its own keeps it.
function pageDocument(pageText, layerSource, state, baseAddress) {
  const dark = `<style>html{color-scheme:dark;background:${PAGE_BACKGROUND}}</style>`;
  const live = maskInert(pageText);
  const tail =
    `<script type="application/json" id="compass-notes-state">${jsonForScript(state)}</script>` +
    `<script>${scriptSafe(layerSource)}</script>` +
    `<script>(${bootInFrame.toString()})();</script>`;
  const closes = [...live.matchAll(/<\/body\s*>/gi)];
  const end = closes.length ? closes[closes.length - 1].index : pageText.length;
  // A `>` inside a quoted attribute does not end the tag.
  const opener = /<head(?=[\s/>])(?:[^>"']|"[^"]*"|'[^']*')*>/i.exec(live) ||
    /<html(?=[\s/>])(?:[^>"']|"[^"]*"|'[^']*')*>/i.exec(live) || /<!doctype[^>]*>/i.exec(live);
  const top = opener ? opener.index + opener[0].length : 0;
  if (top > end) return pageText.slice(0, end) + tail + pageText.slice(end);
  const base = baseAddress && !/<base\b[^>]*\shref\s*=/i.test(live)
    ? `<base href="${baseAddress.replace(/&/g, "&amp;").replace(/"/g, "&quot;")}">` +
      `<script>(${keepFragmentsInPage.toString()})();</script>`
    : "";
  return pageText.slice(0, top) + base + dark + pageText.slice(top, end) + tail + pageText.slice(end);
}

class CompassReview extends Plugin {
  async onload() {
    this.startupReady = false;
    this.finishedHoldMs = FINISHED_HOLD_MS;
    this.reviewWrites = new Set();
    this.reviewWriteErrors = new Map();
    // Review state a previous instance of this plugin saved before reloading itself,
    // request id -> saved entry; each is restored when its request is claimed.
    this.carried = await this.loadCarried();
    this.carriedOnDisk = this.carried.size > 0;
    // Counts the chart renders so each Mermaid render gets an element id of its own.
    this.chartSeq = 0;
    // request id -> {request, path, files: [{file, why}], states: Map(file ->
    // {read, note}), index, comments: Map(file outside the review -> note),
    // edited: Set(path), choiceAnswers: Map(file -> {choice -> {state, note}}),
    // decisionAnswers: Map(file -> {D-NN -> {state, note}})}
    // in arrival order; the panel lists it newest first.
    this.pending = new Map();
    // The page frames in the review panel and the view panel, each
    // {entry, i, file, notesPath, frame, ...}, and the writes of each notes
    // file, which follow one another.
    this.pages = new Set();
    this.noteQueues = new Map();
    // The writes of pages that failed and wait to be made again.
    this.heldWrites = new Set();
    // The place of each write of a page among all of them, and what the pages last
    // wrote in each part of a notes file: its path -> part -> `{ n, value }`.
    this.writeCount = 0;
    this.wrote = new Map();
    for (const [id, svg] of Object.entries(COMPASS_ICONS)) {
      try {
        addIcon(id, svg);
      } catch (_) {
        // An Obsidian without `addIcon` shows the words alone.
      }
    }
    this.registerView(PANEL_TYPE, (leaf) => new ReviewPanelView(leaf, this));
    this.registerView(VIEW_TYPE, (leaf) => new ViewPanelView(leaf, this));
    this.addCommand({
      id: "open-review-page",
      name: "Open review page",
      callback: () => this.openReviewPage().catch((e) => this.fail("open review page", e)),
    });
    this.addCommand({
      id: "open-view-panel",
      name: "Open Compass view panel",
      callback: () => this.openViewPanel().catch((e) => this.fail("open view panel", e)),
    });
    this.addRibbonIcon(ICON.view, "Open Compass view panel", () =>
      this.openViewPanel().catch((e) => this.fail("open view panel", e))
    );
    this.registerObsidianProtocolHandler("compass-review", (params) =>
      this.onRequest(params.request, params.at).catch((e) => this.fail("request", e))
    );
    this.registerEvent(this.app.workspace.on("file-open", (file) => this.onFileOpen(file)));
    this.registerEvent(this.app.workspace.on("layout-change", () => this.refresh()));
    this.registerEvent(this.app.vault.on("rename", (file, oldPath) => this.onRename(file, oldPath)));
    this.registerEvent(this.app.vault.on("modify", (file) => this.onModify(file)));
    this.registerEvent(this.app.workspace.on("editor-change", (editor, info) => this.onEditorChange(info)));
    this.registerDomEvent(window, "message", (event) => this.onPageMessage(event));
    // A page is not told that its field was left for another part of the window.
    this.registerDomEvent(window, "focusin", (event) => {
      for (const rec of this.pages) if (rec.typing && event.target !== rec.frame) this.setTyping(rec, false);
    });
    this.registerInterval(
      window.setInterval(() => this.recheck().catch((e) => console.error("[compass-review] recheck failed", e)), RECHECK_MS)
    );
    this.app.workspace.onLayoutReady(async () => {
      try {
        await this.scanPending();
        if (this.scanProblem) {
          this.showReloadRecovery("Pending reviews could not be restored completely.");
          return;
        }
        await this.clearCarried();
        this.startupReady = true;
      } catch (e) {
        this.fail("scan", e);
        this.showReloadRecovery("Pending reviews could not be restored completely.");
      }
    });
  }

  onunload() {
    this.unloaded = true;
    for (const write of this.heldWrites) clearTimeout(write.timer);
    document.querySelectorAll(".compass-review-bar").forEach((el) => el.remove());
  }

  async openReviewPage() {
    const adapter = this.app.vault.adapter;
    const file = this.app.workspace.getActiveFile();
    if (!file) {
      new Notice("Compass Review: no document is open");
      return;
    }
    for (const dir of REVIEW_DIRS) {
      if (!(await adapter.exists(dir))) continue;
      const id = await openReviewOf(adapter, dir, file.path);
      if (id === null) continue;
      const serve = `${dir}/${SERVE_FILE}`;
      const service = (await adapter.exists(serve)) ? serviceOf(await adapter.read(serve)) : null;
      if (service === null || !(await serviceProves(service))) {
        new Notice("Compass Review: the review service is not running");
        return;
      }
      if (!(await openInBrowser(barAddress(service, id)))) new Notice("Compass Review: the browser could not be opened");
      return;
    }
    new Notice("Compass Review: no open review lists this document");
  }

  fail(where, err) {
    console.error(`[compass-review] ${where} failed`, err);
    new Notice(`Compass Review: ${where} failed - ${(err && err.message) || err}`);
  }

  async readRequest(path) {
    const request = JSON.parse(await this.app.vault.adapter.read(path));
    const listed = request && request.files;
    const badFiles = listed !== undefined && !(Array.isArray(listed) && listed.every((f) => f && typeof f.file === "string"));
    if (!request || typeof request.id !== "string" || typeof request.file !== "string" || badFiles) {
      throw new Error(`malformed request ${path}`);
    }
    return request;
  }

  // Requests written while Obsidian was closed, or before a reload, get their
  // card and bar without raising the window.
  async scanPending() {
    this.scanProblem = false;
    const adapter = this.app.vault.adapter;
    for (const dir of REVIEW_DIRS) {
      if (!(await adapter.exists(dir))) continue;
      const { files } = await adapter.list(dir);
      for (const path of files) {
        if (!path.endsWith(".request.json")) continue;
        try {
          const request = await this.readRequest(path);
          if (request.surface && request.surface !== SURFACE) continue;
          if (await isClosed(adapter, path, request)) continue;
          this.track(request, path);
          await this.restoreSent(this.pending.get(request.id));
        } catch (e) {
          this.scanProblem = true;
          console.error("[compass-review] skipped", path, e);
        }
      }
    }
    this.refresh();
  }

  // A newer request that lists any file of an older one replaces the older one,
  // whose request file `compass review` has already removed.
  // A revisable review whose every row is sent and whose files the newer one all
  // lists is closed by it and leaves.
  track(request, path) {
    const files = filesOf(request);
    const replaced = [];
    for (const [id, entry] of this.pending) {
      if (id === request.id) continue;
      const held = new Set(entry.files.filter((f) => !entry.states.get(f.file).sent).map((f) => f.file));
      const shared = files.some((f) => held.has(f.file));
      if (shared) {
        replaced.push(entry);
        this.dropReview(id);
      } else if (this.settled(entry) && entry.files.every((mine) => files.some((f) => f.file === mine.file))) {
        this.dropReview(id);
      }
    }
    const known = this.pending.get(request.id);
    if (known) {
      known.request = request;
      known.path = path;
      known.files = files;
      for (const f of files) if (!known.states.has(f.file)) known.states.set(f.file, newState());
      known.index = Math.min(known.index, files.length - 1);
      return;
    }
    // What the human wrote or changed on files both reviews list carries over.
    const created = {
      request,
      path,
      files,
      states: new Map(files.map((f) => [f.file, newState()])),
      index: 0,
      comments: new Map(),
      carriedComments: new Map(),
      edited: new Set(),
      unindexed: new Set(),
      choiceAnswers: new Map(),
      decisionAnswers: new Map(),
    };
    this.restoreCarried(created);
    for (const old of replaced) {
      if (old.arrivedUnfocused) created.arrivedUnfocused = true;
      for (const f of files) {
        if (old.states.has(f.file) && !old.states.get(f.file).sent) created.states.set(f.file, old.states.get(f.file));
      }
      for (const f of files) if (old.choiceAnswers.has(f.file)) created.choiceAnswers.set(f.file, old.choiceAnswers.get(f.file));
      for (const f of files) if (old.decisionAnswers.has(f.file)) created.decisionAnswers.set(f.file, old.decisionAnswers.get(f.file));
      for (const [file, note] of old.comments) created.comments.set(file, note);
      for (const [file, note] of old.carriedComments) created.carriedComments.set(file, note);
      for (const file of old.edited) created.edited.add(file);
    }
    this.pending.set(request.id, created);
    if (!request.surface || request.surface === SURFACE) this.markSeen(path);
  }

  // Marks the documents that `<id>.verdict.<n>.json` files already answer as
  // sent, each at the verdict it stands at (its highest revision's, else its
  // answer's), so a card opened later shows them settled.
  async restoreSent(entry) {
    if (!entry) return;
    const carriedNotes = entry.carriedNotes || new Set();
    const answered = new Set();
    const settle = (item) => {
      const target = Number.isInteger(item.index) ? entry.files[item.index] : null;
      if (!target || !VERDICTS.includes(item.verdict)) return;
      const state = entry.states.get(target.file);
      answered.add(item.index);
      state.sent = true;
      state.verdict = item.verdict;
      state.read = state.read || item.read === true;
      if (!carriedNotes.has(target.file) && typeof item.note === "string") state.note = item.note;
    };
    const adapter = this.app.vault.adapter;
    if (await adapter.exists(verdictPathFor(entry.path))) {
      let whole = null;
      try {
        whole = JSON.parse(await adapter.read(verdictPathFor(entry.path)));
      } catch (e) {
        whole = null;
      }
      if (whole && VERDICTS.includes(whole.verdict)) {
        entry.files.forEach((f, index) => {
          const item = Array.isArray(whole.files) && whole.files[index] ? whole.files[index] : {};
          const note = entry.files.length === 1 ? whole.notes : item.note;
          settle({ ...item, index, verdict: VERDICTS.includes(item.verdict) ? item.verdict : whole.verdict, note });
        });
      }
    }
    for (const { answer } of await partialAnswers(adapter, entry.path)) answer.files.forEach(settle);
    if (entry.files.length > 1) {
      for (const i of await movedPositions(adapter, entry.path, entry.files.length)) {
        const state = entry.states.get(entry.files[i].file);
        if (!state.sent) state.moved = true;
      }
    }
    // A revision counts only for a document that has an answer.
    for (const { i, answer } of await revisionAnswers(this.app.vault.adapter, entry.path)) {
      if (!answered.has(i)) continue;
      settle(answer.files[0]);
      if (!carriedNotes.has(entry.files[i].file)) {
        entry.states.get(entry.files[i].file).note = typeof answer.files[0].note === "string" ? answer.files[0].note : "";
      }
    }
    delete entry.carriedNotes;
  }

  // Writes `<id>.seen` beside a request this plugin has just taken up, so
  // `compass review` knows Obsidian holds it. A failed write is logged.
  markSeen(requestPath) {
    const target = seenPathFor(requestPath);
    Promise.resolve()
      .then(() => this.app.vault.adapter.write(target, ""))
      .catch((e) => console.error("[compass-review] could not write", target, e));
  }

  async onRequest(path, opensAt) {
    if (!path) throw new Error("the compass-review link names no request");
    const request = await this.readRequest(path);
    const listed = filesOf(request).map((f) => f.file);
    const indexed = await Promise.all(listed.map((file) => this.indexFile(file)));
    const at = listed.indexOf(request.file);
    const head = at >= 0 ? indexed[at] : await this.indexFile(request.file);
    if (head === null) throw new Error(`file not in this vault: ${request.file}`);
    // Read before anything raises the window.
    const hadFocus = this.windowHasFocus();
    this.track(request, path);
    const entry = this.pending.get(request.id);
    listed.forEach((file, i) => {
      if (indexed[i] === "unindexed") entry.unindexed.add(file);
      else entry.unindexed.delete(file);
    });
    await this.restoreSent(entry);
    if (hadFocus !== null) entry.arrivedUnfocused = entry.arrivedUnfocused === true || !hadFocus;
    let question = null;
    if (opensAt === "first-question") {
      await this.readOpenQuestions(entry).catch((e) => console.warn("[compass-review] the questions of a review could not be read", e));
      const touring = await this.holdsStartingTour(entry).catch((e) => console.warn("[compass-review] the tour of a review could not be read", e));
      if (!touring) question = this.openQuestionsOf(entry).first;
    }
    await this.openPanel();
    if (question) await this.showQuestion(entry, question);
    else await this.visit(entry, 0, true);
    this.raise();
    this.refresh();
  }

  // The vault's file at `path`. A file on disk that the vault index lacks is
  // handed to the vault adapter to index (`reconcileInternalFile`, which stats
  // the file and adds it to the index as Obsidian's file watcher does), then
  // waited on for up to INDEX_WAIT_MS. Resolves to the file; to "unindexed"
  // when it is on disk but still not in the index; to null when it is not on
  // disk or sits under a folder or name starting with a dot, which Obsidian
  // never indexes.
  async indexFile(path) {
    const vault = this.app.vault;
    const known = vault.getAbstractFileByPath(path);
    if (known) return known;
    if (path.split("/").some((part) => part.startsWith("."))) return null;
    const adapter = vault.adapter;
    if (!(await adapter.exists(path))) return null;
    try {
      if (typeof adapter.reconcileInternalFile === "function") await adapter.reconcileInternalFile(path);
      else if (typeof adapter.reconcileFile === "function") await adapter.reconcileFile(path, path);
    } catch (e) {
      console.error("[compass-review] could not index", path, e);
    }
    const limit = Number.isFinite(this.indexWaitMs) ? this.indexWaitMs : INDEX_WAIT_MS;
    for (let waited = 0; ; waited += INDEX_POLL_MS) {
      const file = vault.getAbstractFileByPath(path);
      if (file) return file;
      if (waited >= limit) return "unindexed";
      await new Promise((resolve) => setTimeout(resolve, INDEX_POLL_MS));
    }
  }

  // Brings a file into view: in the pane that already shows it, else in the
  // current pane. The editor takes keyboard focus unless `focus` is false.
  // `state` is the open state the pane takes, such as {eState: {line}}.
  // A file on disk that Obsidian has not indexed throws an UnindexedError.
  async showFile(path, focus = true, state = undefined) {
    const file = await this.indexFile(path);
    if (file === "unindexed") throw new UnindexedError(path);
    if (!file) throw new Error(`file not in this vault: ${path}`);
    const open = this.app.workspace
      .getLeavesOfType("markdown")
      .find((leaf) => leaf.view.file && leaf.view.file.path === path);
    const leaf = open || this.app.workspace.getLeaf(false);
    await leaf.openFile(file, state);
    this.app.workspace.setActiveLeaf(leaf, { focus });
  }

  // Opens file `i` of a review and moves its walk there, marking it read. A
  // file Obsidian has not indexed is marked on its row instead.
  async visit(entry, i, focus = false) {
    const target = entry && entry.files[i];
    if (!target) return;
    this.visiting = entry;
    try {
      if (isPagePath(target.file)) this.reachPage(entry, target.file);
      else await this.showFile(target.file, focus);
    } catch (e) {
      if (!(e instanceof UnindexedError)) throw e;
      entry.unindexed.add(target.file);
      entry.index = i;
      this.refresh();
      return;
    } finally {
      if (this.visiting === entry) this.visiting = null;
    }
    entry.unindexed.delete(target.file);
    this.markVisited(entry, target.file);
    this.refresh();
  }

  markVisited(entry, path) {
    const i = entry.files.findIndex((f) => f.file === path);
    if (i < 0) return;
    entry.index = i;
    entry.states.get(path).read = true;
  }

  // Index of the next file not yet read after the one the walk is on, wrapping
  // round; -1 when every file is read.
  nextUnreadIndex(entry) {
    const n = entry.files.length;
    for (let k = 1; k < n; k++) {
      const i = (entry.index + k) % n;
      if (!entry.states.get(entry.files[i].file).read) return i;
    }
    return -1;
  }

  stepBy(entry, delta) {
    const i = entry.index + delta;
    if (i < 0 || i >= entry.files.length) return Promise.resolve();
    return this.visit(entry, i).catch((e) => this.fail("open file", e));
  }

  // Opens the review panel in the right sidebar when it is not open, and
  // reveals it.
  async openPanel() {
    const workspace = this.app.workspace;
    let leaf = workspace.getLeavesOfType(PANEL_TYPE)[0];
    if (!leaf) {
      leaf = workspace.getRightLeaf(false);
      if (!leaf) throw new Error("no right sidebar to hold the review panel");
      await leaf.setViewState({ type: PANEL_TYPE, active: true });
    }
    await workspace.revealLeaf(leaf);
    this.renderPanel();
  }

  // A file coming into view: a listed file is marked read and becomes the one
  // its review's walk is on. A file a card opened moves that card's walk only.
  onFileOpen(file) {
    if (file && file.extension === "md") {
      for (const entry of this.visiting ? [this.visiting] : this.pending.values()) this.markVisited(entry, file.path);
    }
    this.refresh();
  }

  // A renamed file keeps its mark, note and edit under its new path.
  onRename(file, oldPath) {
    for (const entry of this.pending.values()) {
      const listed = entry.files.find((f) => f.file === oldPath);
      if (listed) {
        listed.file = file.path;
        entry.states.set(file.path, entry.states.get(oldPath));
        entry.states.delete(oldPath);
        entry.request.file = entry.files[0].file;
      }
      if (entry.choiceAnswers.has(oldPath)) {
        entry.choiceAnswers.set(file.path, entry.choiceAnswers.get(oldPath));
        entry.choiceAnswers.delete(oldPath);
      }
      if (entry.decisionAnswers.has(oldPath)) {
        entry.decisionAnswers.set(file.path, entry.decisionAnswers.get(oldPath));
        entry.decisionAnswers.delete(oldPath);
      }
      if (entry.comments.has(oldPath)) {
        entry.comments.set(file.path, entry.comments.get(oldPath));
        entry.comments.delete(oldPath);
      }
      if (entry.edited.delete(oldPath)) entry.edited.add(file.path);
    }
    this.refresh();
  }

  // Typing in an editor is an edit to the file it shows. It lands on every
  // pending review that lists the file; a file no review lists lands on none.
  onEditorChange(info) {
    const file = info && info.file;
    if (!file || typeof file.path !== "string" || !file.path.endsWith(".md")) return;
    for (const entry of this.pending.values()) {
      if (!entry.files.some((f) => f.file === file.path)) continue;
      entry.edited.add(file.path);
      this.refreshCard(entry);
    }
  }

  // The version named by manifest.json in this plugin's own folder: what a
  // plugin update leaves on disk while this instance keeps running its older
  // code. Null, with the reason logged once, when the file cannot be read.
  async installedVersion() {
    try {
      const dir = this.manifest && this.manifest.dir;
      if (typeof dir !== "string" || !dir) throw new Error("the plugin folder is unknown");
      const manifest = JSON.parse(await this.app.vault.adapter.read(`${dir}/manifest.json`));
      if (!manifest || typeof manifest.version !== "string" || !manifest.version) throw new Error("manifest.json has no version");
      this.manifestProblem = null;
      return manifest.version;
    } catch (e) {
      const problem = (e && e.message) || String(e);
      if (this.manifestProblem !== problem) console.warn(`[compass-review] cannot read the installed manifest: ${problem}`);
      this.manifestProblem = problem;
      return null;
    }
  }

  // Loads the plugin again when the folder holds a different version than this
  // instance was loaded at, so an update takes effect without restarting
  // Obsidian. Obsidian enables a plugin with the manifest it read at start-up,
  // so the manifests are read again between disabling and enabling; the new
  // instance then reports the version on disk. Each version is reloaded for
  // once per app, kept under RELOAD_MARK on the app, so neither this instance
  // nor the one the reload loaded repeats it, even when the new instance still
  // reports the old version. What the human has typed on pending cards is saved
  // first and restored by the new instance when it claims the same requests.
  // True when a reload ran.
  async reloadWhenUpdated() {
    if (this.reloadRequestWork || this.appReloadRequested) return false;
    if (!this.startupReady && this.carriedOnDisk) return false;
    const version = await this.installedVersion();
    if (this.reloadRequestWork || this.appReloadRequested || this.unloaded) return false;
    if (version === null || version === this.manifest.version || version === this.reloadedFor) return false;
    if (version === this.app[RELOAD_MARK]) return false;
    this.reloadedFor = version;
    this.app[RELOAD_MARK] = version;
    this.versionReloading = true;
    const plugins = this.app.plugins;
    try {
      do {
        await this.finishReviewWrites();
        if (!(await this.saveCarried())) {
          this.versionReloading = false;
          this.showReloadRecovery("The pending reviews could not be saved.");
          return false;
        }
      } while (this.reviewWrites.size || this.reviewWriteErrors.size);
      await plugins.disablePlugin(PLUGIN_ID);
    } catch (e) {
      this.versionReloading = false;
      console.error(`[compass-review] reload for version ${version} failed`, e);
      this.showReloadRecovery((e && e.message) || String(e));
      return false;
    }
    try {
      if (typeof plugins.loadManifests === "function") await plugins.loadManifests();
    } catch (e) {
      console.error("[compass-review] reading the plugin manifests again failed", e);
    }
    try {
      await plugins.enablePlugin(PLUGIN_ID);
      this.versionReloading = false;
      return true;
    } catch (e) {
      this.versionReloading = false;
      console.error(`[compass-review] enabling version ${version} failed, trying again`, e);
      this.retryEnable();
      return false;
    }
  }

  // The plugin is off after a failed enable. One more attempt after a short
  // delay; when that fails too, the human is told to switch it on.
  retryEnable() {
    const timer = setTimeout(async () => {
      try {
        const plugins = this.app.plugins;
        if (plugins.enabledPlugins && plugins.enabledPlugins.has(PLUGIN_ID)) return;
        await plugins.enablePlugin(PLUGIN_ID);
      } catch (e) {
        console.error("[compass-review] enabling failed again", e);
        new Notice("Compass Review could not restart after an update. Switch it on in Settings > Community plugins.");
      }
    }, this.reloadRetryMs === undefined ? RELOAD_RETRY_MS : this.reloadRetryMs);
    if (timer && timer.unref) timer.unref();
  }

  carriedPath() {
    const dir = this.manifest && this.manifest.dir;
    return typeof dir === "string" && dir ? `${dir}/${CARRIED_FILE}` : null;
  }

  // Writes the state of every pending card to the plugin folder, keyed by request id.
  async saveCarried() {
    const target = this.carriedPath();
    if (!target || this.carriedReadError) return false;
    try {
      let serialized;
      do {
        serialized = this.carriedState();
        await this.app.vault.adapter.write(target, serialized);
      } while (serialized !== this.carriedState());
      return true;
    } catch (e) {
      console.error("[compass-review] could not save the pending reviews", e);
      return false;
    }
  }

  carriedState() {
    const saved = {};
    for (const [id, entry] of this.pending) {
      saved[id] = {
        states: [...entry.states],
        index: entry.index,
        comments: [...entry.comments],
        carriedComments: [...entry.carriedComments],
        edited: [...entry.edited],
        choiceAnswers: [...entry.choiceAnswers],
        decisionAnswers: [...entry.decisionAnswers],
        arrivedUnfocused: entry.arrivedUnfocused === true,
      };
    }
    return JSON.stringify(saved);
  }

  // Tracks review operations through their disk writes and state updates.
  async reviewWrite(key, operation) {
    const work = Promise.resolve().then(operation);
    this.reviewWrites.add(work);
    try {
      const result = await work;
      this.reviewWriteErrors.delete(key);
      return result;
    } catch (e) {
      this.reviewWriteErrors.set(key, e);
      throw e;
    } finally {
      this.reviewWrites.delete(work);
    }
  }

  async finishReviewWrites() {
    while (this.reviewWrites.size) await Promise.all([...this.reviewWrites]);
    if (this.reviewWriteErrors.size) throw this.reviewWriteErrors.values().next().value;
    if (this.heldWrites.size) throw new Error("words of a page are not saved yet");
  }

  showReloadRecovery(problem) {
    if (this.reloadRecoveryShown === problem) return;
    this.reloadRecoveryShown = problem;
    new Notice(`Compass Review: ${problem} ${RELOAD_RECOVERY}`, 0);
  }

  // Captures text buffers so changes during asynchronous persistence are saved too.
  openEditorState() {
    const workspace = this.app.workspace;
    if (typeof workspace.iterateAllLeaves !== "function") throw new Error("Open editor saves cannot be confirmed.");
    const views = new Set();
    workspace.iterateAllLeaves((leaf) => {
      if (leaf.view && leaf.view.file) views.add(leaf.view);
    });
    return [...views].map((view) => ({
      view,
      file: view.file.path,
      text: typeof view.getViewData === "function" ? view.getViewData() :
        view.editor && typeof view.editor.getValue === "function" ? view.editor.getValue() : null,
    }));
  }

  editorsMatch(saved) {
    const current = this.openEditorState();
    return current.length === saved.length && current.every((state, i) =>
      state.view === saved[i].view && state.file === saved[i].file && state.text === saved[i].text);
  }

  // TextFileView.save writes buffers immediately, including Fountain's editor.
  async saveOpenEditors(editors) {
    for (const { view } of editors) {
      if (typeof view.save === "function") await view.save();
      else if (view.editor || typeof view.requestSave === "function" || typeof view.getViewData === "function") {
        throw new Error(`The editor for ${view.file.path} cannot confirm a save.`);
      }
    }
  }

  async persistForAppReload() {
    let editors;
    do {
      await this.finishReviewWrites();
      editors = this.openEditorState();
      await this.saveOpenEditors(editors);
      await this.finishReviewWrites();
      if (!(await this.saveCarried())) throw new Error("The pending reviews could not be saved.");
    } while (this.reviewWrites.size || this.reviewWriteErrors.size || !this.editorsMatch(editors));
  }

  // Serializes one-use requests until a reload is acknowledged or needs recovery.
  async consumeReloadRequest() {
    if (!this.startupReady || this.unloaded || this.versionReloading) return;
    if (this.reloadRequestWork) return this.reloadRequestWork;
    this.reloadRequestWork = this.readReloadRequest();
    try {
      await this.reloadRequestWork;
    } finally {
      this.reloadRequestWork = null;
    }
  }

  async readReloadRequest() {
    const dir = this.manifest && this.manifest.dir;
    if (typeof dir !== "string" || !dir) return;
    const target = `${dir}/${RELOAD_REQUEST_FILE}`;
    const adapter = this.app.vault.adapter;
    let request;
    let serialized;
    if (this.reloadRequestSuperseded) return;
    try {
      if (!(await adapter.exists(target))) return;
      serialized = await adapter.read(target);
      request = JSON.parse(serialized);
      if (!request || request.version !== 1 || !Array.isArray(request.plugins) || !request.plugins.length ||
          new Set(request.plugins).size !== request.plugins.length ||
          !request.plugins.every((id) => typeof id === "string" && Object.prototype.hasOwnProperty.call(BUNDLED_PLUGIN_FILES, id))) {
        throw new Error("The bundled-plugin reload request is malformed.");
      }
      const configDir = this.app.vault.configDir;
      if (typeof configDir !== "string" || !configDir) throw new Error("The vault configuration folder is unknown.");
      const listed = JSON.parse(await adapter.read(`${configDir}/community-plugins.json`));
      if (!Array.isArray(listed) || !listed.every((id) => typeof id === "string")) throw new Error("The enabled-plugin list is unreadable.");
      if (!request.plugins.every((id) => listed.includes(id))) {
        await adapter.remove(target);
        return;
      }
      for (const id of request.plugins) {
        const installed = `${configDir}/plugins/${id}`;
        for (const file of BUNDLED_PLUGIN_FILES[id]) {
          if (!(await adapter.exists(`${installed}/${file}`))) throw new Error(`The installed ${id} plugin is missing ${file}.`);
        }
        const manifest = JSON.parse(await adapter.read(`${installed}/manifest.json`));
        if (!manifest || manifest.id !== id || typeof manifest.version !== "string" || !manifest.version) {
          throw new Error(`The installed ${id} manifest is unreadable.`);
        }
      }
      const running = this.app.plugins && this.app.plugins.enabledPlugins;
      if (!running || typeof running.has !== "function") throw new Error("The running enabled plugins cannot be checked.");
      if (request.plugins.every((id) => running.has(id))) {
        await adapter.remove(target);
        return;
      }
      if (typeof request.error === "string" && request.error) {
        this.showReloadRecovery(request.error);
        return;
      }
      if (serialized === this.reloadRequestTried) return;
      this.reloadRequestTried = serialized;
      const commands = this.app.commands;
      if (!commands || typeof commands.executeCommandById !== "function") throw new Error("App reload is unavailable.");
      await this.persistForAppReload();
      const latest = JSON.parse(await adapter.read(`${configDir}/community-plugins.json`));
      if (!Array.isArray(latest) || !latest.every((id) => typeof id === "string")) throw new Error("The enabled-plugin list is unreadable.");
      if (!request.plugins.every((id) => latest.includes(id))) {
        await adapter.remove(target);
        return;
      }
      await adapter.remove(target);
      await this.persistForAppReload();
      if ((await commands.executeCommandById("app:reload")) !== true) throw new Error("App reload could not run.");
      this.appReloadRequested = true;
    } catch (e) {
      const problem = (e && e.message) || String(e);
      this.showReloadRecovery(problem);
      if (request && request.version === 1 && Array.isArray(request.plugins)) {
        try {
          // A request published while this attempt ran stays as published and is read on the next load.
          if (!(await adapter.exists(target)) || (await adapter.read(target)) === serialized) {
            await adapter.write(target, JSON.stringify({ ...request, error: problem }));
          } else {
            this.reloadRequestSuperseded = true;
          }
        } catch (writeError) {
          console.error("[compass-review] could not record reload recovery", writeError);
        }
      }
    }
  }

  // The state saved by the instance this one replaced; an empty map when there is none.
  async loadCarried() {
    const target = this.carriedPath();
    const saved = new Map();
    if (!target) return saved;
    try {
      const adapter = this.app.vault.adapter;
      if (!(await adapter.exists(target))) return saved;
      const parsed = JSON.parse(await adapter.read(target));
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("The saved reviews are malformed.");
      for (const [id, entry] of Object.entries(parsed)) {
        if (!entry || typeof entry !== "object" || Array.isArray(entry)) throw new Error("A saved review is malformed.");
        saved.set(id, entry);
      }
    } catch (e) {
      this.carriedReadError = e;
      console.error("[compass-review] could not read the saved reviews", e);
    }
    return saved;
  }

  // Empties the saved state once the requests have been claimed.
  async clearCarried() {
    if (this.carriedReadError) return;
    const target = this.carriedPath();
    const had = this.carriedOnDisk;
    this.carried = new Map();
    this.carriedOnDisk = false;
    if (!target || !had) return;
    try {
      await this.app.vault.adapter.write(target, "{}");
    } catch (e) {
      console.error("[compass-review] could not clear the saved reviews", e);
    }
  }

  // Puts the saved state of a request onto its freshly created entry, for the
  // files the request still lists.
  restoreCarried(entry) {
    const saved = this.carried && this.carried.get(entry.request.id);
    if (!saved) return;
    this.carried.delete(entry.request.id);
    entry.carriedNotes = new Set();
    const pairs = (list) => (Array.isArray(list) ? list.filter((p) => Array.isArray(p) && typeof p[0] === "string") : []);
    for (const [file, state] of pairs(saved.states)) {
      if (entry.states.has(file) && state && typeof state === "object") {
        if (typeof state.note === "string" && state.note) entry.carriedNotes.add(file);
        entry.states.set(file, {
          read: state.read === true,
          note: typeof state.note === "string" ? state.note : "",
          verdict: VERDICTS.includes(state.verdict) ? state.verdict : null,
          sent: state.sent === true,
        });
      }
    }
    if (Number.isInteger(saved.index)) entry.index = Math.max(0, Math.min(saved.index, entry.files.length - 1));
    for (const [file, note] of pairs(saved.comments)) if (typeof note === "string") entry.comments.set(file, note);
    for (const [file, note] of pairs(saved.carriedComments)) if (typeof note === "string") entry.carriedComments.set(file, note);
    for (const file of Array.isArray(saved.edited) ? saved.edited : []) if (typeof file === "string") entry.edited.add(file);
    const listed = new Set(entry.files.map((f) => f.file));
    for (const [file, answers] of pairs(saved.choiceAnswers)) {
      if (listed.has(file) && answers && typeof answers === "object") entry.choiceAnswers.set(file, Object.assign(Object.create(null), answers));
    }
    for (const [file, answers] of pairs(saved.decisionAnswers)) {
      if (listed.has(file) && answers && typeof answers === "object") entry.decisionAnswers.set(file, Object.assign(Object.create(null), answers));
    }
    if (saved.arrivedUnfocused === true) entry.arrivedUnfocused = true;
  }

  // Reloads the plugin when it was updated on disk, then drops reviews whose
  // request file was removed or whose verdict another surface already wrote.
  async recheck() {
    if (this.unloaded || this.versionReloading || this.appReloadRequested) return;
    if (this.reloadRequestWork) return this.reloadRequestWork;
    if (await this.reloadWhenUpdated()) return;
    await this.consumeReloadRequest();
    const adapter = this.app.vault.adapter;
    const dead = [];
    for (const [id, entry] of this.pending) {
      if (await isClosed(adapter, entry.path, entry.request)) dead.push(id);
      else if (entry.holdUntil !== undefined) {
        this.clearHold(entry);
        for (const rec of [...this.pages]) if (rec.entry === entry) this.dropPage(rec);
      }
    }
    for (const id of dead) this.dropReview(id);
    if (this.pending.size === 0) this.asideOwed = false;
    this.sweepPages();
    await this.pollPages();
    this.refresh();
  }

  // Whether this Obsidian window has focus; null when it cannot be read, in
  // which case the review follows its request's `return`.
  windowHasFocus() {
    try {
      return !!electronRemote().getCurrentWindow().isFocused();
    } catch (e) {
      return null;
    }
  }

  // A brief always-on-top lifts the window over the foreground one, which a
  // plain focus() is refused on Windows.
  raise() {
    try {
      const win = electronRemote().getCurrentWindow();
      if (win.isMinimized()) win.restore();
      win.setAlwaysOnTop(true);
      win.show();
      win.focus();
      setTimeout(() => win.setAlwaysOnTop(false), 500);
    } catch (e) {
      this.fail("raise", e);
    }
  }

  stepAside() {
    try {
      const remote = electronRemote();
      if (process.platform === "darwin") remote.app.hide();
      else remote.getCurrentWindow().minimize();
    } catch (e) {
      this.fail("step aside", e);
    }
  }

  entryFor(path) {
    for (const entry of this.pending.values()) if (entry.files.some((f) => f.file === path)) return entry;
    return null;
  }

  refresh() {
    this.sweepPages();
    this.decorate();
    this.renderPanel();
    this.renderViewPanel();
  }

  // The board follows the file it shows when that file changes on disk. While
  // a spec is in view, a change to any markdown document redraws it too, since
  // the plans and research that link the spec feed its strip.
  onModify(file) {
    if (!file) return;
    const pushed = this.pushNotesOf(file.path);
    if (pushed) return pushed;
    const active = this.app.workspace.getActiveFile();
    if (active && file.path === active.path) {
      this.renderViewPanel();
      return;
    }
    if (active && file.path === ledgerPathFor(active.path)) {
      this.renderViewPanel();
      return;
    }
    const scriptInView = this.app.workspace.getLeavesOfType(VIEW_TYPE).some((leaf) => leaf.view && leaf.view.scriptPath === file.path);
    if (scriptInView) {
      for (const leaf of this.app.workspace.getLeavesOfType(VIEW_TYPE)) if (leaf.view) leaf.view.heldPath = null;
      this.renderViewPanel();
      return;
    }
    const specInView = this.app.workspace.getLeavesOfType(VIEW_TYPE).some((leaf) => leaf.view && leaf.view.specPath);
    if (specInView && /\.md$/.test(file.path)) this.renderViewPanel();
  }

  // ---- the page beside its record ----

  // Walking onto a page whose earlier read failed tries it again.
  reachPage(entry, file) {
    const rec = entry.pages && entry.pages.get(file);
    if (rec && rec.failed) this.dropPage(rec);
  }

  // The review panel's page of listed file `i`: read, with the layer and the
  // notes file's state, then shown in the card by `syncPage`.
  startPage(entry, i) {
    const file = entry.files[i].file;
    if (!entry.pages) entry.pages = new Map();
    const rec = this.newPageRecord(entry, i, file, null);
    entry.pages.set(file, rec);
    this.pages.add(rec);
    this.loadPage(rec)
      .then(
        () => this.refreshCard(entry),
        (e) => {
          rec.failed = true;
          console.warn(`[compass-review] the page ${file} could not be shown`, e);
        }
      )
      .catch((e) => console.error("[compass-review] drawing the page failed", e));
    return rec;
  }

  newPageRecord(entry, i, file, view) {
    return {
      entry,
      i,
      file,
      view,
      notesPath: entry ? notesPathFor(entry.path, i) : null,
      doc: null,
      frame: null,
      pageText: null,
      failed: false,
      loaded: false,
      building: false,
      again: false,
      dirty: false,
      lastText: null,
      lastStatus: "null",
      lastTour: tourKey(null),
      tourAt: null,
      questionGo: null,
      typing: false,
      stale: false,
      toldStale: null,
      toldField: null,
      field: null,
      pushTurn: 0,
      deliveredTurn: 0,
      load: newLoad(),
    };
  }

  async loadPage(rec) {
    const text = await this.app.vault.adapter.read(rec.file);
    rec.doc = await this.pageSrcdoc(rec, text);
  }

  // The text of a notes file, null when there is no such file; a read that fails throws.
  async readNotesText(path) {
    const adapter = this.app.vault.adapter;
    return (await adapter.exists(path)) ? adapter.read(path) : null;
  }

  // The highest number among the review's `<id>.send.<n>.json` files, 0 for none.
  async lastSendNumber(entry) {
    const stem = sendStemFor(entry.path);
    const cut = stem.lastIndexOf("/");
    const dir = cut < 0 ? "/" : stem.slice(0, cut);
    let last = 0;
    try {
      const listed = await this.app.vault.adapter.list(dir);
      for (const name of (listed && listed.files) || []) {
        if (!name.startsWith(stem)) continue;
        const hit = /^(\d+)\.json$/.exec(name.slice(stem.length));
        if (hit) last = Math.max(last, Number(hit[1]));
      }
    } catch (e) {
      last = 0;
    }
    return last;
  }

  // The text of the frame for `rec`: the page, the layer and the state of the
  // notes file of the review the page is listed in. The review state list
  // (`machine.js`) comes first in the layer; when it cannot be read, holds no
  // table or holds a table that is not sound, the page shows that as an error
  // in place of the list.
  async pageSrcdoc(rec, pageText) {
    let layer = "";
    let machineError = null;
    try {
      const machineText = await this.app.vault.adapter.read(`${this.manifest.dir}/${MACHINE_FILE}`);
      machineError = machineTableError(machineText);
      if (!machineError) layer += machineText + "\n";
    } catch (e) {
      machineError = `${MACHINE_FILE} cannot be read: ${e && e.message ? e.message : e}`;
      console.warn(`[compass-review] the review state list ${MACHINE_FILE} could not be read`, e);
    }
    layer += machineGuardSource(machineError) + "\n";
    try {
      layer += await this.app.vault.adapter.read(`${this.manifest.dir}/${NOTES_LAYER_FILE}`);
    } catch (e) {
      console.warn(`[compass-review] the note layer ${NOTES_LAYER_FILE} could not be read`, e);
    }
    try {
      layer += "\n" + (await this.app.vault.adapter.read(`${this.manifest.dir}/${WIDGETS_FILE}`));
    } catch (e) {
      console.warn(`[compass-review] the widgets ${WIDGETS_FILE} could not be read`, e);
    }
    try {
      layer += "\n" + (await this.app.vault.adapter.read(`${this.manifest.dir}/${CHARACTER_FILE}`));
    } catch (e) {
      console.warn(`[compass-review] the character ${CHARACTER_FILE} could not be read`, e);
    }
    let saved = { notes: [], draft: "", status: null, tour: [], tour_plan: [], answers: {}, widgets: [] };
    let seenRound = 0;
    let sends = 0;
    rec.answerFields = pageAnswerFields(pageText);
    rec.lastText = null;
    rec.lastStatus = "null";
    rec.ownStatus = null;
    rec.lastTour = tourKey(null);
    rec.load = newLoad();
    const load = rec.load;
    if (rec.entry) {
      let text = null;
      try {
        text = await this.readNotesText(rec.notesPath);
      } catch (e) {
        console.warn(`[compass-review] ${rec.notesPath} could not be read`, e);
      }
      const body = text === null ? null : parseNotesBody(text);
      if (body) {
        saved = {
          notes: body.notes,
          draft: typeof body.draft === "string" ? body.draft : "",
          draft_note: typeof body.draft_note === "string" ? body.draft_note : null,
          drafts: isPlain(body.drafts) ? body.drafts : {},
          status: isPlain(body.status) ? body.status : null,
          tour: Array.isArray(body.tour) ? body.tour : [],
          tour_plan: tourPlanOf(body),
          answers: isPlain(body.answers) ? body.answers : {},
          widgets: heldWidgets(body),
        };
        for (const [note, text] of Object.entries(saved.drafts)) keepDraft(load, note, text);
        if (saved.draft_note) keepDraft(load, saved.draft_note, saved.draft);
        seenRound = Number.isInteger(body.tour_seen) ? body.tour_seen : 0;
        rec.lastText = text;
        rec.ownStatus = saved.status;
        rec.lastTour = tourKey(body);
        for (const n of body.notes) {
          if (!isPlain(n) || typeof n.id !== "string") continue;
          load.loaded.add(n.id);
          load.base.set(n.id, cloneJson(n));
        }
      }
      sends = await this.lastSendNumber(rec.entry);
      saved.status = (await this.judgedStatus(rec)) || saved.status;
      rec.lastStatus = JSON.stringify(saved.status);
    }
    rec.openIds = openQuestionIds(rec.answerFields, saved.answers);
    rec.pageText = pageText;
    const adapter = this.app.vault.adapter;
    const address = typeof adapter.getResourcePath === "function" ? adapter.getResourcePath(rec.file) : "";
    return pageDocument(pageText, layer, { saved, sends, seen_round: seenRound, document: rec.i }, address);
  }

  // Makes the frame of the page of `rec` in `slot`, once. The frame stays where
  // it was made: a frame inserted in the document again loads its page again.
  placeFrame(rec, slot) {
    if (rec.frame) return;
    const frame = slot.createEl("iframe", {
      cls: "compass-page-frame",
      attr: { sandbox: PAGE_SANDBOX, srcdoc: rec.doc, title: "Page of the record under review" },
    });
    frame.addEventListener("load", () => this.onPageLoad(rec));
    rec.frame = frame;
  }

  // Shows the frame of the page the walk is on, in the card's slot, and keeps
  // the frames of the other pages out of sight; a settled review has none.
  syncPage(entry, card) {
    const slot = card.compassParts.pageSlot;
    const settled = this.settled(entry);
    let open = false;
    entry.files.forEach((f, i) => {
      if (!isPagePath(f.file)) return;
      let rec = entry.pages && entry.pages.get(f.file);
      if (settled) {
        if (rec) this.dropPage(rec);
        return;
      }
      if (!rec && i === entry.index) rec = this.startPage(entry, i);
      if (!rec || rec.failed || rec.doc === null) return;
      this.placeFrame(rec, slot);
      const shown = i === entry.index;
      rec.frame.style.display = shown ? "" : "none";
      if (shown && slot.contains(rec.frame)) open = true;
    });
    setClass(slot, "is-open", open);
  }

  dropPage(rec) {
    this.pages.delete(rec);
    if (rec.frame) rec.frame.remove();
    rec.frame = null;
    if (rec.entry && rec.entry.pages && rec.entry.pages.get(rec.file) === rec) rec.entry.pages.delete(rec.file);
  }

  // Drops the frames of reviews that left the panel, of panels that were closed
  // and of views drawn over.
  sweepPages() {
    for (const rec of [...this.pages]) {
      const gone = rec.view
        ? !rec.frame ||
          !rec.view.contentEl.contains(rec.frame) ||
          !this.app.workspace.getLeavesOfType(VIEW_TYPE).some((leaf) => leaf.view === rec.view)
        : this.pending.get(rec.entry.request.id) !== rec.entry ||
          (!!rec.frame &&
            !this.app.workspace.getLeavesOfType(PANEL_TYPE).some((leaf) => leaf.view && leaf.view.contentEl && leaf.view.contentEl.contains(rec.frame)));
      if (gone) this.dropPage(rec);
    }
  }

  dropReview(id) {
    const entry = this.pending.get(id);
    if (!entry) return false;
    if (!this.unloaded && entry.holdUntil === undefined) {
      const drawn = [...this.pages].filter((rec) => rec.entry === entry && rec.frame && rec.loaded);
      if (drawn.length > 0) {
        entry.holdUntil = Date.now() + this.finishedHoldMs;
        for (const rec of drawn) {
          rec.finishedTold = true;
          rec.finishedSeen = false;
          this.post(rec, { type: "finished" });
        }
        const timer = setTimeout(() => {
          this.releaseHold(entry).catch((e) => console.warn("[compass-review] ending a review's hold failed", e));
        }, this.finishedHoldMs);
        if (timer && typeof timer.unref === "function") timer.unref();
        entry.holdTimer = timer;
        return true;
      }
    }
    if (entry.holdUntil !== undefined && Date.now() < entry.holdUntil) return true;
    return this.pending.delete(id);
  }

  async releaseHold(entry) {
    if (this.unloaded || entry.holdUntil === undefined || this.pending.get(entry.request.id) !== entry) return;
    let closed = true;
    try {
      closed = await isClosed(this.app.vault.adapter, entry.path, entry.request);
    } catch (e) {
      console.warn("[compass-review] a held review could not be checked", e);
    }
    if (this.unloaded || this.pending.get(entry.request.id) !== entry) return;
    if (closed) {
      this.clearHold(entry);
      this.pending.delete(entry.request.id);
    } else {
      this.clearHold(entry);
      for (const rec of [...this.pages]) if (rec.entry === entry) this.dropPage(rec);
    }
    this.refresh();
  }

  clearHold(entry) {
    for (const rec of this.pages) if (rec.entry === entry) { rec.finishedTold = false; rec.finishedSeen = false; }
    if (entry.holdTimer) clearTimeout(entry.holdTimer);
    delete entry.holdTimer;
    delete entry.holdUntil;
  }

  post(rec, message) {
    try {
      if (rec.frame && rec.frame.contentWindow) rec.frame.contentWindow.postMessage(message, "*");
    } catch (e) {
      console.warn("[compass-review] a message to the page was not delivered", e);
    }
  }

  // The first load of the frame, and the load that follows a new srcdoc, make
  // the page ready for messages. Any other load is the browser drawing the frame
  // again after Obsidian moved the panel around it (to another sidebar or
  // window), with the srcdoc it was made with; the frame is then given a srcdoc
  // built from the notes file as it reads now. A load that arrives while that
  // srcdoc is being built is left to the load of the new one.
  onPageLoad(rec) {
    if (rec.building) return;
    if (rec.loaded) {
      this.reloadPage(rec);
      return;
    }
    rec.loaded = true;
    rec.typing = false;
    rec.stale = false;
    rec.toldStale = null;
    if (!rec.again) {
      this.deliverWaiting(rec);
      return;
    }
    rec.again = false;
    this.rereadPage(rec)
      .then(() => {
        if (rec.loaded) this.deliverWaiting(rec);
      })
      .catch((e) => console.warn("[compass-review] the page could not be read again", e));
  }

  // Sends a page that became ready what was held for it.
  deliverWaiting(rec) {
    if (rec.field) {
      // The focus goes back to the page unless the person took it elsewhere meanwhile.
      const { activeElement, body } = rec.frame.ownerDocument || document;
      const focus = !activeElement || activeElement === body || activeElement === rec.frame;
      if (focus) rec.frame.focus();
      this.post(rec, { type: "field-go", field: rec.field, focus });
      rec.field = null;
    }
    if (rec.tourAt !== null) {
      this.post(rec, { type: "tour-at", order: rec.tourAt });
      rec.tourAt = null;
    }
    if (rec.questionGo) this.sendQuestionGo(rec);
    if (!rec.dirty) return;
    rec.dirty = false;
    this.pushNotes(rec, true).catch((e) => console.warn("[compass-review] reading the notes failed", e));
  }

  // Gives the frame a srcdoc built from the page and notes files as they read
  // now; a failure leaves the page the frame holds ready for messages. A frame
  // that is still loading is read again once it has loaded, so one load is in
  // flight at a time.
  async reloadPage(rec) {
    if (!rec.loaded) {
      rec.again = true;
      return;
    }
    rec.loaded = false;
    rec.building = true;
    try {
      rec.doc = await this.pageSrcdoc(rec, await this.app.vault.adapter.read(rec.file));
      if (rec.frame) rec.frame.setAttribute("srcdoc", rec.doc);
    } catch (e) {
      rec.loaded = true;
      rec.field = null;
      this.post(rec, { type: "field-stay" });
      if (rec.questionGo) this.sendQuestionGo(rec);
      console.warn("[compass-review] the page could not be redrawn", e);
    } finally {
      rec.building = false;
    }
  }

  // Loads the frame of `rec` again when the page's file no longer holds the
  // text the frame was built from. A page on which the person types, or that
  // wrote something not yet stored, stays until neither is so (`readStale`).
  // The new page is given the field that had the cursor.
  async rereadPage(rec) {
    const isOld = async () => (await this.app.vault.adapter.read(rec.file)) !== rec.pageText;
    const lastWrite = () => (rec.entry ? this.noteQueues.get(rec.entry.path) : null);
    if (!rec.frame) return;
    if (!(await isOld())) {
      if (rec.toldStale !== null) this.post(rec, { type: "page", state: "idle" });
      rec.toldStale = null;
      return;
    }
    await lastWrite();
    // A page that is asked for its field takes no keys until it goes or is told to stay.
    const asked = rec.loaded && this.mayGo(rec);
    let field = null;
    let old = false;
    let stays = true;
    try {
      field = asked ? await this.askField(rec) : null;
      await lastWrite();
      old = await isOld();
      stays = rec.loaded && !this.mayGo(rec);
    } finally {
      if (asked && (stays || !old)) this.post(rec, { type: "field-stay" });
    }
    if (!rec.frame || !old) return;
    if (stays) {
      rec.stale = true;
      rec.toldStale = null;
      this.tellStale(rec);
      return;
    }
    if (rec.loaded) rec.field = field;
    await this.reloadPage(rec);
  }

  // The field of the page that has the cursor, as the page tells it, or null: a
  // page without the focus has none, and one that does not answer is not waited for.
  askField(rec) {
    if (rec.frame.ownerDocument ? rec.frame.ownerDocument.activeElement !== rec.frame : document.activeElement !== rec.frame) return null;
    return new Promise((resolve) => {
      const told = (field) => {
        clearTimeout(timer);
        resolve(isPlain(field) ? field : null);
      };
      const timer = setTimeout(told, FIELD_WAIT_MS);
      rec.toldField = told;
      this.post(rec, { type: "field-ask" });
    });
  }

  // Whether the page in the frame of `rec` can give way to a new one: the person
  // does not type on it, and all it wrote is stored.
  mayGo(rec) {
    return !rec.typing && rec.load.writes.size === 0;
  }

  // Tells a page that is kept that its file changed, and whether words of it that
  // could not be stored hold the new version back.
  tellStale(rec) {
    const unsaved = [...rec.load.writes.values()].some((write) => write.tries > 0);
    if (!rec.stale || rec.toldStale === unsaved) return;
    rec.toldStale = unsaved;
    this.post(rec, { type: "page", state: "stale", ...(unsaved ? { unsaved } : {}) });
  }

  setTyping(rec, on) {
    rec.typing = on;
    this.readStale(rec);
  }

  // Loads a page that was kept though its file changed, once it can go.
  readStale(rec) {
    if (!rec.stale || !this.mayGo(rec)) return;
    rec.stale = false;
    this.rereadPage(rec).catch((e) => console.warn("[compass-review] the page could not be read again", e));
  }

  // Moves the tour to step `order` on the review's document at `position`: the walk shows that
  // document's page, and the page plays the tour from that step once its frame is loaded.
  async handTour(entry, position, order) {
    if (!entry || !Number.isInteger(position) || !Number.isInteger(order) || order < 1) return;
    const target = entry.files[position];
    if (!target || !isPagePath(target.file)) return;
    await this.visit(entry, position);
    const rec = entry.pages && entry.pages.get(target.file);
    if (!rec) return;
    if (rec.frame && rec.loaded) this.post(rec, { type: "tour-at", order });
    else rec.tourAt = order;
  }

  // Walks to the page at `index` and brings its question `id` into view, once the page listens.
  async showQuestion(entry, { index, id }) {
    await this.visit(entry, index);
    const rec = entry.pages && entry.pages.get(entry.files[index].file);
    if (!rec) return;
    rec.questionGo = id;
    if (rec.frame && rec.loaded) this.sendQuestionGo(rec);
  }

  sendQuestionGo(rec) {
    // A sandboxed frame takes the focus only when its parent gives it.
    if (rec.frame && typeof rec.frame.focus === "function") rec.frame.focus();
    this.post(rec, { type: "question-go", id: rec.questionGo });
    rec.questionGo = null;
  }

  // Tells the pages of the review file at `path` what Compass wrote there.
  // Returns the work, or null when no page has that file.
  pushNotesOf(path) {
    const recs = [...this.pages].filter((r) => r.entry && r.notesPath === path);
    if (recs.length === 0) return null;
    return Promise.all(recs.map((r) => this.pushNotes(r, false))).catch((e) =>
      console.warn("[compass-review] reading the notes failed", e)
    );
  }

  async pollPages() {
    for (const rec of [...this.pages]) {
      if (!rec.entry || !rec.frame) continue;
      try {
        await this.pushNotes(rec, false);
        await this.pushStatus(rec);
      } catch (e) {
        console.warn("[compass-review] reading the notes failed", e);
      }
    }
  }

  // The status the review's files and the owning session's turn give the page,
  // or null where the status of the notes file says it all.
  async judgedStatus(rec) {
    try {
      if (!this.machine) {
        const text = await this.app.vault.adapter.read(`${this.manifest.dir}/${MACHINE_FILE}`);
        const held = { exports: {} };
        new Function("module", "self", text)(held, {});
        this.machine = held.exports;
      }
      return await this.machine.readShown(machineFiles(this.app.vault.adapter), rec.entry.path, Date.now() / 1000);
    } catch (e) {
      console.warn("[compass-review] the state of the review could not be read", e);
      return null;
    }
  }

  // Posts the status to the page when it differs from the one it holds.
  async pushStatus(rec) {
    if (!rec.entry || !rec.frame || !rec.loaded) return;
    const status = (await this.judgedStatus(rec)) || rec.ownStatus || null;
    if (JSON.stringify(status) === rec.lastStatus) return;
    rec.lastStatus = JSON.stringify(status);
    this.post(rec, { type: "status", status });
  }

  // Posts the replies and tour of the notes file and the status to the page. A file
  // that is not whole, or is the one the page already has, posts nothing, and a
  // read that began before a newer read was posted is dropped.
  async pushNotes(rec, force) {
    if (!rec.entry || !rec.frame) return;
    const turn = ++rec.pushTurn;
    const text = await this.readNotesText(rec.notesPath);
    if (text === null || (!force && text === rec.lastText)) return;
    const body = parseNotesBody(text);
    if (!body) return;
    if (turn < rec.deliveredTurn) return;
    rec.lastText = text;
    if (!rec.loaded) {
      rec.dirty = true;
      return;
    }
    rec.deliveredTurn = turn;
    this.post(rec, { type: "replies", notes: notesForFrame(rec.load.idMap, body.notes) });
    if (Array.isArray(body.tour) && body.tour.length > 0 && tourKey(body) !== rec.lastTour) {
      rec.lastTour = tourKey(body);
      this.post(rec, { type: "tour", steps: body.tour, plan: tourPlanOf(body) });
    }
    rec.ownStatus = isPlain(body.status) ? body.status : null;
    await this.pushStatus(rec);
  }

  // A message from a page frame. Only the frames this add-on drew are heard,
  // and only the documented types; the file written is always the notes file of
  // the frame's own review and page.
  onPageMessage(event) {
    try {
      const data = event && event.data;
      const source = event && event.source;
      if (!source || !isPlain(data) || typeof data.type !== "string") return;
      const rec = [...this.pages].find((r) => r.frame && r.frame.contentWindow === source);
      if (!rec || !rec.entry) return;
      const { load } = rec;
      if (data.type === "typing") {
        this.setTyping(rec, data.on === true);
        return;
      }
      if (data.type === "field") {
        if (rec.toldField) rec.toldField(data.field);
        return;
      }
      if (data.type === "finished-seen") {
        if (rec.entry.holdUntil !== undefined) {
          rec.finishedSeen = true;
          const waiting = [...this.pages].some((r) => r.entry === rec.entry && r.frame && r.loaded && r.finishedTold && !r.finishedSeen);
          if (waiting) return;
          this.releaseHold(rec.entry).catch((e) => console.warn("[compass-review] ending a review's hold failed", e));
        }
        return;
      }
      if (data.type === "questions") {
        if (!Array.isArray(data.ids) || !data.ids.every((id) => typeof id === "string")) return;
        rec.openIds = data.ids.slice();
        this.refreshCard(rec.entry);
        return;
      }
      if (data.type === "tour-hand") {
        this.handTour(rec.entry, data.position, data.order).catch((e) => console.warn("[compass-review] moving the tour failed", e));
        return;
      }
      if (data.type === "notes") {
        if (!Array.isArray(data.notes)) return;
        const notes = data.notes.filter((n) => isPlain(n) && typeof n.id === "string" && n.id !== "");
        const rev = Number.isInteger(data.rev) ? data.rev : null;
        load.posted = notes;
        this.keepWriting(rec, load, "notes", async (write) => {
          let claimed = notes;
          const whole = await this.writeNamed(rec, load, (body) => {
            const claim = claimNoteIds(load, notes, body.notes);
            claimed = claim.claimed.map((n) => this.withoutTaken(rec, write, n, body.notes, claim.bases.get(n.id)));
            body.notes = mergeNotes(body.notes, claimed, claim.bases);
          }, (read) => holdsNotes(read, claimed));
          if (!whole) return false;
          for (const n of notes) load.base.set(n.id, cloneJson(n));
          if (rec.load !== load) return true;
          if (rev !== null) this.post(rec, { type: "saved", rev });
          const shown = notesForFrame(load.idMap, whole.notes);
          if (holdsMoreThan(shown, notes)) this.post(rec, { type: "replies", notes: shown });
          return true;
        });
      } else if (data.type === "draft") {
        if (typeof data.note !== "string" || typeof data.text !== "string") return;
        const text = data.text;
        const sent = load.posted;
        keepDraft(load, data.note, text);
        const own = load.drafts.get(data.note) || new Set();
        let note;
        let kept;
        let isLeft = false;
        const hadNone = text === "" && own.size === 0;
        const known = hadNone || isUnsaved(load, data.note, sent) ? [] : [`draft ${load.idMap.get(data.note) || data.note}`];
        this.keepWriting(rec, load, `draft ${data.note}`, (write) =>
          this.writeNamed(rec, load, (body) => {
            note = this.nameNote(rec, load, write, body, data.note, sent);
            const drafts = isPlain(body.drafts) ? { ...body.drafts } : {};
            if (typeof body.draft_note === "string" && typeof body.draft === "string" && body.draft !== "" &&
                !(body.draft_note in drafts)) drafts[body.draft_note] = body.draft;
            // An emptied draft clears no text that another page wrote, and a page that is gone writes over none.
            const held = note in drafts ? drafts[note] : "";
            isLeft = this.isTaken(rec, write, `draft ${note}`, held, own.has(held) ? held : "") ||
              ((text === "" || rec.load !== load || !rec.frame) && held !== "" && !own.has(held) &&
                !(write.tries > 0 && this.isOurs(rec, write.n, `draft ${note}`, held)));
            if (isLeft) return false;
            if (!hadNone) this.markWrite(rec, write, `draft ${note}`, text);
            if (text === "") delete drafts[note];
            else drafts[note] = text;
            body.drafts = drafts;
            if (isPlain(body.drafts_by)) {
              delete body.drafts_by[note];
              if (Object.keys(body.drafts_by).length === 0) delete body.drafts_by;
            }
            if (text === "") {
              if (!(body.draft_note && body.draft_note !== note)) {
                body.draft = "";
                delete body.draft_note;
              }
            } else {
              body.draft = text;
              body.draft_note = note;
            }
            kept = body.draft;
            return true;
          }, (read) => read.draft === kept && (text === "" ? !(isPlain(read.drafts) && note in read.drafts)
            : isPlain(read.drafts) && read.drafts[note] === text)).then((whole) => {
            if ((whole || (isLeft && text === "")) && rec.load === load) this.post(rec, { type: "draft-saved", note: data.note, rev: data.rev });
            return !!whole || isLeft;
          }), known
        );
      } else if (data.type === "send") {
        const at = data.at;
        const named = Array.isArray(data.notes) ? data.notes.filter((id) => typeof id === "string") : [];
        const sent = load.posted;
        const number = data.n;
        this.enqueueNotes(rec, async () => {
          await this.writeSend(rec, load, at, named, sent);
          if (rec.load === load && Number.isInteger(number)) this.post(rec, { type: "send-saved", n: number });
        });
      } else if (data.type === "answer") {
        if (typeof data.id !== "string" || data.id.trim() === "" || typeof data.text !== "string") return;
        if (data.choice !== null && data.choice !== undefined && typeof data.choice !== "string") return;
        const choice = typeof data.choice === "string" && data.choice.trim() !== "" ? data.choice.trim() : null;
        if (choice !== null && /\s/.test(choice)) return;
        const { id, text } = data;
        const rev = Number.isInteger(data.rev) ? data.rev : null;
        const fields = rec.answerFields && rec.answerFields.size > 0 ? rec.answerFields : null;
        const field = fields ? fields.get(id) : null;
        if (fields && (!field || (choice !== null && ![...fields.values()].some((held) => held.choices.includes(choice))))) return;
        const about = field ? field.about : "";
        const at = new Date().toISOString();
        let isLeft = false;
        this.keepWriting(rec, load, `answer ${id}`, async (write) => {
          const whole = await this.writeNotes(rec, (body) => {
            if (!isPlain(body.answers)) body.answers = {};
            isLeft = this.isTaken(rec, write, `answer ${id}`, body.answers[id]) || (isPlain(body.answers[id]) && body.answers[id].at > at);
            if (isLeft) return false;
            body.answers[id] = { choice, text, about, at };
            this.markWrite(rec, write, `answer ${id}`, body.answers[id]);
            return true;
          }, (read) => isPlain(read.answers) && isPlain(read.answers[id]) && read.answers[id].text === text && read.answers[id].choice === choice);
          if (whole && rev !== null && rec.load === load) this.post(rec, { type: "saved", rev });
          return !!whole || isLeft;
        }, [`answer ${id}`]);
      } else if (data.type === "widget") {
        const record = data.record;
        if (!isPlain(record) || typeof record.type !== "string" || record.type.trim() === "" ||
            typeof record.id !== "string" || record.id.trim() === "") return;
        const rev = Number.isInteger(data.rev) ? data.rev : null;
        const word = record.choice !== undefined ? record.choice : record.picked;
        const asAnswer = (record.choice !== undefined || record.picked !== undefined) && typeof record.text === "string" &&
          rec.answerFields && rec.answerFields.has(record.id);
        let choice = null;
        if (asAnswer) {
          if (word !== null && word !== undefined && typeof word !== "string") return;
          choice = typeof word === "string" && word.trim() !== "" && word !== "-" ? word.trim() : null;
          if (choice !== null && (/\s/.test(choice) || ![...rec.answerFields.values()].some((held) => held.choices.includes(choice)))) return;
        }
        const at = new Date().toISOString();
        const key = widgetKey(record);
        const about = asAnswer ? rec.answerFields.get(record.id).about : "";
        let isLeft = false;
        this.keepWriting(rec, load, `pick ${key}`, async (write) => {
          const whole = await this.writeNotes(rec, (body) => {
            if (!isPlain(body.widgets)) body.widgets = {};
            isLeft = this.isTaken(rec, write, `pick ${key}`, body.widgets[key]) || (isPlain(body.widgets[key]) && body.widgets[key].at > at);
            if (isLeft) return false;
            const legacy = body.widgets[`${record.type}:${record.id}`];
            if (isPlain(legacy) && isPlain(legacy.record) && legacy.record.type === record.type && legacy.record.id === record.id) {
              delete body.widgets[`${record.type}:${record.id}`];
            }
            body.widgets[key] = { record: cloneJson(record), at };
            this.markWrite(rec, write, `pick ${key}`, body.widgets[key]);
            if (asAnswer) {
              if (!isPlain(body.answers)) body.answers = {};
              if (!this.isTaken(rec, write, `answer ${record.id}`, body.answers[record.id])) {
                body.answers[record.id] = { choice, text: record.text, about, at };
                this.markWrite(rec, write, `answer ${record.id}`, body.answers[record.id]);
              }
            }
            return true;
          }, (read) => isPlain(read.widgets) && isPlain(read.widgets[key]) &&
            JSON.stringify(read.widgets[key].record) === JSON.stringify(record));
          if (whole && rev !== null && rec.load === load) this.post(rec, { type: "saved", rev });
          return !!whole || isLeft;
        }, asAnswer ? [`pick ${key}`, `answer ${record.id}`] : [`pick ${key}`]);
      } else if (data.type === "tour") {
        if (data.seen !== true || !Number.isInteger(data.round) || data.round < 1) return;
        const round = data.round;
        this.keepWriting(rec, load, "tour", () =>
          this.writeNotes(rec, (body) => {
            const seen = Number.isInteger(body.tour_seen) ? body.tour_seen : 0;
            body.tour_seen = Math.max(seen, round);
            if (round >= seen) delete body.tour_seen_page;
            return true;
          }, (read) => read.tour_seen >= round)
        );
      } else if (data.type === "move-accepted") {
        if (typeof data.note !== "string" || typeof data.card_id !== "string" || data.card_id === "") return;
        const { card_id: cardId } = data;
        const sent = load.posted;
        let note;
        let isLeft = false;
        let isDone = false;
        const answers = (n) => isPlain(n.proposal) && n.proposal.card_id === cardId;
        this.keepWriting(rec, load, `move ${data.note}`, (write) =>
          this.writeNamed(rec, load, (body) => {
            note = this.nameNote(rec, load, write, body, data.note, sent);
            const held = body.notes.find((n) => isPlain(n) && n.id === note);
            const base = load.base.get(data.note);
            isLeft = !held || this.isTaken(rec, write, `note ${note} anchor`, held.anchor, base ? base.anchor : held.anchor);
            // The proposal is answered also where the note went on to another card.
            isDone = !held || (isLeft && !answers(held));
            if (isDone) return false;
            if (!isLeft) {
              held.anchor = { ...(isPlain(held.anchor) ? held.anchor : {}), card_id: cardId };
              this.markWrite(rec, write, `note ${note} anchor`, held.anchor);
            }
            if (answers(held)) delete held.proposal;
            return true;
          }, (read) => {
            const held = read.notes.find((n) => isPlain(n) && n.id === note);
            return !!held && !answers(held) && (isLeft || (isPlain(held.anchor) && held.anchor.card_id === cardId));
          }).then((whole) => !!whole || isDone)
        );
      }
    } catch (e) {
      this.fail("page message", e);
    }
  }

  // Runs `work` after the writes already waiting on the same review.
  enqueueNotes(rec, work) {
    const key = rec.entry.path;
    const before = this.noteQueues.get(key) || Promise.resolve();
    const next = before
      .then(() => this.reviewWrite(`notes:${key}:${rec.i}`, work))
      .catch((e) => this.fail("saving notes", e));
    this.noteQueues.set(key, next);
    return next;
  }

  // Makes the write `work` of the page load `load`, and one that failed again
  // until it is stored or the page writes something newer in its `place`. `work`,
  // given the write, answers false, or throws, when it did not store; one that is
  // made again leaves what `isTaken` names as it is. `parts` are the parts of the
  // notes file it is known to write before it reads the file. `found` holds what
  // the first try found in each part, and `before` the same of the writes in its
  // place that were not stored. A write is told as failed the first time only.
  keepWriting(rec, load, place, work, parts = []) {
    const older = load.writes.get(place);
    if (older) {
      clearTimeout(older.timer);
      this.heldWrites.delete(older);
    }
    const write = { work, tries: 0, timer: null, n: ++this.writeCount, found: new Map(), before: new Map(older ? [...older.before, ...older.found] : []) };
    for (const part of parts) this.lastWrote(rec, part).n = write.n;
    load.writes.set(place, write);
    this.makeWrite(rec, load, place, write);
  }

  makeWrite(rec, load, place, write) {
    this.enqueueNotes(rec, async () => {
      if (write.tries > 0 && load.writes.get(place) !== write) return;
      let stored = false;
      let problem = null;
      try {
        // A review that is gone takes no words any more.
        stored = (write.tries > 0 && !(await this.app.vault.adapter.exists(rec.entry.path))) || (await write.work(write)) !== false;
      } catch (e) {
        problem = e;
      }
      if (load.writes.get(place) !== write) {
        if (problem) throw problem;
        return;
      }
      if (stored) {
        load.writes.delete(place);
        this.heldWrites.delete(write);
        this.tellStale(rec);
        // The page is read again after this write has left the queue.
        Promise.resolve().then(() => this.readStale(rec));
        return;
      }
      this.heldWrites.add(write);
      if (!this.unloaded) {
        write.timer = setTimeout(() => this.makeWrite(rec, load, place, write), Math.min(WRITE_LONGEST_WAIT_MS, WRITE_WAIT_MS * 2 ** write.tries));
        if (typeof write.timer.unref === "function") write.timer.unref();
      }
      write.tries += 1;
      this.tellStale(rec);
      if (write.tries === 1) throw problem || new Error("the notes file does not hold what was written");
      console.warn("[compass-review] a write of the page failed again", problem);
    });
  }

  // What the pages last wrote in `part` of the notes file of `rec`, and by which write.
  lastWrote(rec, part) {
    if (!this.wrote.has(rec.notesPath)) this.wrote.set(rec.notesPath, new Map());
    const parts = this.wrote.get(rec.notesPath);
    if (!parts.has(part)) parts.set(part, { n: 0, value: undefined });
    return parts.get(part);
  }

  markWrite(rec, write, part, value) {
    const last = this.lastWrote(rec, part);
    last.n = Math.max(last.n, write.n);
    last.value = value === undefined ? undefined : cloneJson(value);
  }

  // Whether `held`, which `part` of the notes file holds, is what a page wrote there up to write `n`.
  isOurs(rec, n, part, held) {
    const last = this.lastWrote(rec, part);
    return last.n <= n && last.value !== undefined && samePart(held, last.value);
  }

  // Whether `write`, made again, leaves `part` of the notes file as it is: a page wrote
  // something newer there, or it holds something no page wrote since the first try. A
  // first try that could not read the file is taken to have found `known` there. A
  // write that repeats the value of one in its place that was not stored (`again`)
  // goes by the first try of that one.
  isTaken(rec, write, part, held, known = held) {
    if (!write.found.has(part)) write.found.set(part, cloneJson({ value: write.tries > 0 ? known : held, n: write.n }));
    const { value, n, again } = write.found.get(part);
    if (write.tries === 0 && !again) return false;
    if (this.lastWrote(rec, part).n > n) return true;
    return !samePart(held, value) && !this.isOurs(rec, n, part, held);
  }

  // The page's copy `note` for `write`, each field that `isTaken` names as the note of that id in
  // `fileNotes` has it. `base` is the copy the page last loaded or stored; only what differs from it counts.
  withoutTaken(rec, write, note, fileNotes, base) {
    const held = fileNotes.find((n) => isPlain(n) && n.id === note.id);
    const one = { ...note };
    let isChanged = !base || !holdsWords(base, note);
    for (const key of Object.keys(note)) {
      if (["id", "messages", "removed"].includes(key) || (base && sameValue(key, note[key], base[key]))) continue;
      isChanged = true;
      const part = `note ${note.id} ${key}`;
      const before = write.before.get(part);
      if (before && !write.found.has(part) && sameValue(key, note[key], before.wanted)) write.found.set(part, { ...before, again: true });
      const isGone = key === "deleted" && this.lastWrote(rec, `note ${note.id}`).n > write.n;
      const isTaken = this.isTaken(rec, write, part, held ? held[key] : undefined, base ? base[key] : held && held[key]);
      write.found.get(part).wanted = note[key];
      if (held && (isTaken || (write.tries > 0 && isGone))) {
        if (held[key] === undefined) delete one[key];
        else one[key] = held[key];
        continue;
      }
      write.found.get(part).n = write.n;
      this.markWrite(rec, write, part, note[key]);
    }
    if (isChanged) this.markWrite(rec, write, `note ${note.id}`);
    return one;
  }

  // The file's id of the note the page load `load` calls `id`, for `write` (`nameNote`).
  nameNote(rec, load, write, body, id, posted) {
    const before = body.notes;
    const name = nameNote(load, body, id, posted);
    if (body.notes !== before) this.withoutTaken(rec, write, body.notes.at(-1), before);
    return name;
  }

  // Takes the turn on a notes file: the lock file `compass review` also takes,
  // holding a token only this writer knows. A lock older than the command line's
  // limit is a dead writer's and is removed at once; a lock still there when the
  // wait ends is replaced. Returns the token.
  async takeTurn(lock) {
    const adapter = this.app.vault.adapter;
    const token = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
    const end = Date.now() + NOTES_LOCK_WAIT_MS;
    for (;;) {
      if (Date.now() >= end) {
        await adapter.write(lock, token);
        return token;
      }
      if (await this.createLock(lock, token)) return token;
      if (await this.lockIsStale(lock)) {
        try {
          await adapter.remove(lock);
        } catch (e) {
          /* another writer removed it first */
        }
        continue;
      }
      await new Promise((resolve) => setTimeout(resolve, NOTES_LOCK_POLL_MS));
    }
  }

  // Creates the lock file holding `token` when no lock exists; true once the
  // file read back holds the token. A vault on the local file system creates it
  // exclusively; any other adapter writes it after a second look for an existing
  // lock, since its write replaces a file already there.
  async createLock(lock, token) {
    const adapter = this.app.vault.adapter;
    let made = false;
    try {
      const full = typeof adapter.getFullPath === "function" ? adapter.getFullPath(lock) : null;
      if (full) {
        try {
          await require("fs").promises.writeFile(full, token, { flag: "wx" });
          made = true;
        } catch (e) {
          if (e && (e.code === "EEXIST" || e.code === "EPERM" || e.code === "EBUSY")) return false;
        }
      }
    } catch (e) {
      made = false;
    }
    if (!made) {
      if ((await adapter.exists(lock)) || (await adapter.exists(lock))) return false;
      await adapter.write(lock, token);
    }
    try {
      return (await adapter.read(lock)) === token;
    } catch (e) {
      return false;
    }
  }

  // Whether the lock file is older than the command line's limit for a lock.
  async lockIsStale(lock) {
    try {
      const stat = await this.app.vault.adapter.stat(lock);
      return !!stat && Date.now() - stat.mtime > NOTES_LOCK_STALE_MS;
    } catch (e) {
      return false;
    }
  }

  async releaseTurn(lock, token) {
    const adapter = this.app.vault.adapter;
    if ((await adapter.exists(lock)) && (await adapter.read(lock)) === token) await adapter.remove(lock);
  }

  // Puts `text` at `target` whole: a temporary file beside it, then a rename that
  // is tried again while another process holds the file.
  async putWhole(target, text) {
    const adapter = this.app.vault.adapter;
    const tmp = `${target}.${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}.tmp`;
    try {
      await adapter.write(tmp, text);
      for (let attempt = 0; ; attempt++) {
        try {
          await adapter.rename(tmp, target);
          break;
        } catch (e) {
          if (attempt >= NOTES_RENAME_RETRY_MS.length) throw e;
          const wait = NOTES_RENAME_RETRY_MS[attempt];
          await new Promise((resolve) => (wait === 0 ? resolve() : setTimeout(resolve, wait)));
        }
      }
    } finally {
      try {
        if (await adapter.exists(tmp)) await adapter.remove(tmp);
      } catch (e) {
        console.warn("[compass-review] a temporary file was left behind", e);
      }
    }
  }

  // `writeNotes` for a change that may give a note of `load`, the page load that posted
  // it, another id: `load.idMap` keeps the ids it gained only when the file was written.
  async writeNamed(rec, load, change, verify) {
    const before = load.idMap;
    let whole = false;
    load.idMap = new Map(before);
    try {
      whole = await this.writeNotes(rec, change, verify);
    } finally {
      if (!whole) load.idMap = before;
    }
    return whole;
  }

  // Reads the page's notes file under its turn (the lock file `compass review`
  // also takes), lets `change(body)` edit it (a return of false leaves the file
  // alone), writes it whole and reads it back. Returns the body read back when
  // `verify` accepts it, else false.
  async writeNotes(rec, change, verify) {
    const adapter = this.app.vault.adapter;
    const target = rec.notesPath;
    const lock = `${target}.lock`;
    const token = await this.takeTurn(lock);
    try {
      let held = null;
      const text = await this.readNotesText(target);
      if (text !== null) {
        held = parseObject(text);
        for (let tries = 1; held === null && tries < NOTES_READ_TRIES; tries++) {
          await new Promise((resolve) => setTimeout(resolve, NOTES_READ_RETRY_MS));
          held = parseObject((await this.readNotesText(target)) || "");
        }
        if (held === null) throw new Error(`${target} is not whole`);
      }
      const id = String(rec.entry.request.id);
      const body = { id, index: rec.i, file: rec.file, notes: [], draft: "", status: null, tour: [], ...held, id, index: rec.i, file: rec.file };
      if (!Array.isArray(body.notes)) body.notes = [];
      if (change(body) === false) return false;
      await this.putWhole(target, JSON.stringify(body, null, 2));
      const back = await adapter.read(target);
      const whole = parseNotesBody(back);
      if (!whole || !verify(whole)) return false;
      rec.lastText = back;
      return whole;
    } finally {
      try {
        await this.releaseTurn(lock, token);
      } catch (e) {
        console.warn("[compass-review] the notes lock could not be removed", e);
      }
    }
  }

  // Writes the next `<id>.send.<n>.json`, `n` one past the highest on disk,
  // once the notes file holds every note the send names, by the ids of `load`, with
  // every message of its copy in `sent`.
  async writeSend(rec, load, at, named, sent) {
    const { entry } = rec;
    const adapter = this.app.vault.adapter;
    const text = await this.readNotesText(rec.notesPath);
    const held = text === null ? null : parseNotesBody(text);
    const saved = new Map(((held && held.notes) || []).filter(isPlain).map((n) => [n.id, n]));
    const isHeld = (id) => !isUnsaved(load, id, sent) &&
      holdsWords(saved.get(load.idMap.get(id) || id), sent.find((n) => n.id === id));
    if (!named.every(isHeld)) throw new Error(NOT_SENT);
    let n = (await this.lastSendNumber(entry)) + 1;
    while (await adapter.exists(`${sendStemFor(entry.path)}${n}.json`)) n += 1;
    const when = typeof at === "string" && !Number.isNaN(Date.parse(at)) ? at : new Date().toISOString();
    const body = { id: String(entry.request.id), n, index: rec.i, file: rec.file, at: when };
    await this.putWhole(`${sendStemFor(entry.path)}${n}.json`, JSON.stringify(body, null, 2));
  }

  // The page at the top of the view panel for the record in view, in a frame of
  // its own; the notes it holds go to the review that lists the page.
  drawViewPage(root, view, rec) {
    const holder = root.createDiv({ cls: "compass-view-page" });
    const bar = holder.createDiv({ cls: "compass-view-page-bar" });
    if (!rec.entry) bar.createDiv({ cls: "compass-view-page-note", text: "Notes written here are not saved: no review lists this page." });
    const wide = bar.createEl("button", { text: "Open wide" });
    wide.onclick = () => this.openWide().catch((e) => this.fail("open wide", e));
    const slot = holder.createDiv({ cls: "compass-view-page-frame" });
    view.pageRecords = [rec];
    this.pages.add(rec);
    this.placeFrame(rec, slot);
  }

  // Opens the view panel, with the page at its top, in a tab of the main area.
  async openWide() {
    const leaf = this.app.workspace.getLeaf("tab");
    await leaf.setViewState({ type: VIEW_TYPE, active: true });
    await this.app.workspace.revealLeaf(leaf);
  }

  // The vault's markdown documents as [{path, text}] for the strip of the spec
  // at `specPath`, whose own text is `specText`. A document that cannot be
  // read is left out. The documents are read a few at a time and `current()`
  // is asked before each batch: once it is false the reading stops and the
  // result is null, so a draw that a newer one superseded stops costing reads.
  async vaultDocuments(specPath, specText, current) {
    const vault = this.app.vault;
    const files = typeof vault.getMarkdownFiles === "function" ? vault.getMarkdownFiles() : [];
    const docs = [{ path: specPath, text: specText }];
    const others = files.filter((f) => f.path !== specPath);
    for (let i = 0; i < others.length; i += READ_BATCH) {
      if (!current()) return null;
      const batch = await Promise.all(
        others.slice(i, i + READ_BATCH).map(async (f) => {
          try {
            return { path: f.path, text: await vault.adapter.read(f.path) };
          } catch (e) {
            return null;
          }
        })
      );
      docs.push(...batch.filter(Boolean));
    }
    return current() ? docs : null;
  }

  // The `title` property of a file, else its name.
  titleOf(path) {
    const file = this.app.vault.getAbstractFileByPath(path);
    const cache = file && this.app.metadataCache ? this.app.metadataCache.getFileCache(file) : null;
    const title = cache && cache.frontmatter && cache.frontmatter.title;
    return typeof title === "string" && title.trim() ? title.trim() : baseName(path);
  }

  questionOf(entry) {
    return entry.request.title || baseName(entry.files[0].file);
  }

  // The request's project, else the folder holding the vault: the folder above
  // `.compass` when the Obsidian vault is the Compass vault.
  projectOf(request) {
    if (request.project) return request.project;
    const adapter = this.app.vault.adapter;
    const base = typeof adapter.getBasePath === "function" ? adapter.getBasePath() : "";
    const parts = String(base).split(/[\\/]/).filter(Boolean);
    if (parts[parts.length - 1] === ".compass") parts.pop();
    return parts.pop() || "";
  }

  // Each markdown pane shows the bar of the review that lists its file.
  decorate() {
    for (const leaf of this.app.workspace.getLeavesOfType("markdown")) {
      const view = leaf.view;
      const host = view.containerEl;
      const entry = view.file ? this.entryFor(view.file.path) : null;
      const oldBar = host.querySelector(".compass-review-bar");
      const label = entry ? this.barLabel(entry, view.file.path) : null;
      if (!entry) {
        if (oldBar) oldBar.remove();
      } else if (!oldBar || oldBar.dataset.id !== entry.request.id || oldBar.dataset.label !== label) {
        if (oldBar) oldBar.remove();
        host.insertBefore(this.buildBar(entry, label), host.querySelector(".view-content"));
      }
    }
  }

  barLabel(entry, path) {
    const i = entry.files.findIndex((f) => f.file === path);
    return `Review: ${this.questionOf(entry)}, file ${i + 1} of ${entry.files.length}`;
  }

  buildBar(entry, label) {
    const bar = createDiv({ cls: "compass-review-bar" });
    bar.dataset.id = entry.request.id;
    bar.dataset.label = label;
    bar.createSpan({ cls: "compass-review-title", text: label });
    const open = bar.createEl("button", { text: "Open review panel" });
    open.onclick = () => this.openPanel().catch((e) => this.fail("open panel", e));
    return bar;
  }

  // Redraws every open panel; see drawPanel.
  renderPanel() {
    for (const leaf of this.app.workspace.getLeavesOfType(PANEL_TYPE)) {
      if (leaf.view instanceof ReviewPanelView) this.drawPanel(leaf.view);
    }
  }

  // Draws the pending reviews as cards, newest first, the answered ones of
  // revisable reviews after the others. A card is built again
  // only when what it is made of changes (cardSignature); its question, file
  // titles, walk, buttons, fields and the note field for a file in view outside
  // the review are brought up to date in place, so a
  // field being typed in keeps its focus, text and caret. A card that is built
  // again, or moved, while it holds focus gets it back on the same field with
  // the same text and selection. A card that holds a page frame is built again
  // around the frame and stays in place (rebuildCard, orderCards).
  drawPanel(view) {
    this.sweepPages();
    const root = view.contentEl;
    const newest = [...this.pending.values()].reverse();
    const entries = [...newest.filter((e) => !this.settled(e)), ...newest.filter((e) => this.settled(e))];
    const active = this.app.workspace.getActiveFile();
    const other = active && active.extension === "md" ? active : null;
    const otherFor = (entry) => (other && !entry.files.some((f) => f.file === other.path) ? other : null);
    const saved = focusedField(root);
    if (!root.compassHeading || root.children[0] !== root.compassHeading) {
      root.empty();
      root.compassHeading = root.createDiv({ cls: "compass-review-heading", text: "Reviews waiting on you" });
      withIcon(root.compassHeading, ICON.waitingOnYou);
      root.compassEmpty = null;
    }
    const built = new Map();
    for (const el of Array.from(root.children)) if (el.compassParts) built.set(el.dataset.id, el);
    const wanted = new Set(entries.map((entry) => entry.request.id));
    for (const [id, el] of built) if (!wanted.has(id)) el.remove();
    if (entries.length === 0) {
      if (!root.compassEmpty) root.compassEmpty = root.createDiv({ cls: "compass-review-empty", text: "No reviews pending" });
      restoreFocus(root, saved);
      return;
    }
    if (root.compassEmpty) {
      root.compassEmpty.remove();
      root.compassEmpty = null;
    }
    const ordered = entries.map((entry) => {
      const otherFile = otherFor(entry);
      const signature = this.cardSignature(entry);
      if (this.settled(entry) && entry.pages) for (const rec of [...entry.pages.values()]) this.dropPage(rec);
      let card = built.get(entry.request.id);
      if (card && card.dataset.signature !== signature) {
        if (this.holdsPage(card, entry)) {
          this.rebuildCard(card, entry, otherFile);
          card.dataset.signature = signature;
        } else {
          card.remove();
          card = null;
        }
      }
      if (!card) {
        card = this.buildCard(entry, otherFile);
        card.dataset.signature = signature;
      } else {
        this.placeOther(card, entry, otherFile);
      }
      return card;
    });
    this.orderCards(root, ordered);
    for (const entry of entries) this.refreshCardIn(root, entry);
    restoreFocus(root, saved);
  }

  // Whether `card` holds the frame of a page, of `entry` when one is given.
  holdsPage(card, entry) {
    return [...this.pages].some((rec) => rec.frame && (!entry || rec.entry === entry) && card.contains(rec.frame));
  }

  // Puts `cards` into `root` in their order. A card that holds a page frame
  // stays where it is and the others are placed around it: a frame inserted in
  // the document again loads its page again.
  orderCards(root, cards) {
    let next = null;
    for (let i = cards.length - 1; i >= 0; i--) {
      const card = cards[i];
      const at = Array.from(root.children).indexOf(card);
      const stays = at >= 0 && (this.holdsPage(card) || (root.children[at + 1] || null) === next);
      if (!stays) root.insertBefore(card, next);
      next = card;
    }
  }

  // Builds the content of a card that holds a page frame again, around its page
  // slot, which stays in the document with the frame in it. A page the review no
  // longer lists at its place is dropped, and a page whose text changed is read
  // again.
  rebuildCard(card, entry, other) {
    const fresh = this.buildCard(entry, other);
    const parts = fresh.compassParts;
    const slot = card.compassParts.pageSlot;
    const made = Array.from(fresh.children);
    const at = made.indexOf(parts.pageSlot);
    for (const el of Array.from(card.children)) if (el !== slot) el.remove();
    made.forEach((el, i) => {
      if (i !== at) card.insertBefore(el, i < at ? slot : null);
    });
    parts.pageSlot = slot;
    card.compassParts = parts;
    for (const rec of [...entry.pages.values()]) {
      const listed = entry.files[rec.i];
      if (!listed || listed.file !== rec.file) this.dropPage(rec);
      else if (rec.frame) this.rereadPage(rec).catch((e) => console.warn("[compass-review] the page could not be read again", e));
    }
  }

  // What a card is made of: the files it lists with their reasons, and the
  // request's project and session.
  cardSignature(entry) {
    return JSON.stringify([
      entry.files.map((f) => [f.file, f.why]),
      this.projectOf(entry.request),
      typeof entry.request.session === "string" ? entry.request.session : null,
    ]);
  }

  // Fills a card's slot for the markdown file in view outside the review
  // (`other`, or null for none): a note field for that file, whose text lives
  // on the review. Only the slot is redrawn, and only when the file changes.
  placeOther(card, entry, other) {
    const parts = card.compassParts;
    const path = other ? other.path : null;
    if (parts.otherPath === path) return;
    parts.otherPath = path;
    const slot = parts.otherSlot;
    slot.empty();
    if (!other) return;
    const block = slot.createDiv({ cls: "compass-review-this-file" });
    block.createDiv({ cls: "compass-review-label", text: `On this file: ${other.path}` });
    const note = block.createEl("textarea", {
      cls: "compass-review-file-note",
      placeholder: "Note on this file for Claude",
      attr: { rows: "2" },
    });
    note.dataset.field = `other:${other.path}`;
    note.value = entry.comments.get(other.path) || "";
    note.addEventListener("input", () => {
      if (note.value.trim()) entry.comments.set(other.path, note.value);
      else entry.comments.delete(other.path);
      this.refreshCard(entry);
    });
    block.createDiv({
      cls: "compass-review-fine",
      text: "This file is not in the review; the note goes with your answer.",
    });
  }

  // A card for one review, not yet placed in a panel. Each text field carries
  // a `data-field` key naming what it holds, so focus can find it again.
  buildCard(entry, other) {
    const { request } = entry;
    const parts = { rows: [] };
    const card = createDiv({ cls: "compass-review-card", attr: { tabindex: "0" } });
    card.dataset.id = request.id;
    card.compassParts = parts;
    const slim = card.createDiv({ cls: "compass-review-slim" });
    parts.slimText = slim.createSpan({ cls: "compass-review-slim-text" });
    parts.toggle = slim.createEl("button", { cls: "compass-review-slim-change", text: "Change" });
    parts.toggle.onclick = () => {
      entry.expanded = !entry.expanded;
      this.refreshCard(entry);
    };
    parts.done = slim.createEl("button", { cls: "compass-review-slim-done", text: "Done" });
    parts.done.title = "Closes this review; its answers stay as they were sent";
    parts.done.onclick = () => this.closeReview(entry).catch((e) => this.fail("close review", e));
    parts.question = card.createDiv({ cls: "compass-review-question", text: this.questionOf(entry) });
    card.addEventListener("keydown", (event) => {
      const target = event.target;
      const tag = String((target && target.tagName) || "").toLowerCase();
      if (tag === "textarea" || tag === "input") return;
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      if (event.key === "ArrowRight") {
        event.preventDefault();
        this.stepBy(entry, 1);
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        this.stepBy(entry, -1);
      }
    });

    const project = this.projectOf(request);
    const session = typeof request.session === "string" ? request.session.slice(0, 6) : "";
    if (project || session) {
      const who = card.createDiv({ cls: "compass-review-who" });
      if (project) {
        who.createSpan({ cls: "compass-review-label", text: "Project" });
        who.createEl("strong", { text: project });
      }
      if (session) {
        who.createSpan({ cls: "compass-review-label", text: "Session" });
        who.createEl("code", { text: session });
      }
    }

    const nav = card.createDiv({ cls: "compass-review-nav" });
    parts.pos = nav.createSpan({ cls: "compass-review-pos" });
    parts.prev = nav.createEl("button", { text: "Previous" });
    parts.next = nav.createEl("button", { cls: "mod-cta", text: "Next" });
    parts.nextUnread = nav.createEl("button", { text: "Next unread" });
    parts.prev.onclick = () => this.stepBy(entry, -1);
    parts.next.onclick = () => this.stepBy(entry, 1);
    parts.nextUnread.onclick = () => {
      const i = this.nextUnreadIndex(entry);
      return i < 0 ? undefined : this.visit(entry, i).catch((e) => this.fail("open file", e));
    };

    const several = entry.files.length > 1;
    parts.pageSlot = card.createDiv({ cls: "compass-review-page-slot" });
    const rows = card.createDiv({ cls: "compass-review-rows" });
    entry.files.forEach((f, i) => {
      const row = rows.createDiv({ cls: "compass-review-row" });
      const mark = row.createSpan({ cls: "compass-review-mark" });
      const body = row.createDiv({ cls: "compass-review-row-body" });
      const link = body.createEl("a", { cls: "compass-review-file", text: this.titleOf(f.file), href: "#" });
      if (f.why) body.createDiv({ cls: "compass-review-fine", text: f.why });
      const unindexed = body.createDiv({ cls: "compass-review-unindexed" });
      const count = row.createSpan({ cls: "compass-review-fine compass-review-row-count" });
      const sentMark = row.createSpan({ cls: "compass-review-fine compass-review-row-sent" });
      let choice = null;
      let rowNote = null;
      let hint = null;
      if (several) {
        rowNote = row.createEl("textarea", {
          cls: "compass-review-row-note",
          placeholder: "Note on this file (optional)",
          attr: { rows: "2" },
        });
        rowNote.dataset.field = `row:${f.file}`;
        rowNote.addEventListener("click", (event) => event.stopPropagation());
        rowNote.addEventListener("input", () => {
          entry.states.get(f.file).note = rowNote.value;
          this.refreshCard(entry);
        });
        hint = row.createDiv({ cls: "compass-review-need-note" });
        choice = row.createDiv({ cls: "compass-review-row-choice" });
        for (const [verdict, text] of [["approved", "Approve"], ["changes", "Needs changes"]]) {
          const b = choice.createEl("button", { cls: `compass-review-row-${verdict}`, text });
          withIcon(b, verdict === "approved" ? ICON.approved : ICON.needsChanges);
          b.onclick = (event) => {
            if (event && event.stopPropagation) event.stopPropagation();
            if (verdict === "changes" && !this.fileHasFeedback(entry, f.file)) return this.askForNote(entry, f.file);
            return this.sendRows(entry, [i], verdict).catch((e) => this.fail("verdict", e));
          };
          choice[verdict] = b;
        }
      }
      const open = () => this.visit(entry, i).catch((e) => this.fail("open file", e));
      link.addEventListener("click", (event) => {
        event.preventDefault();
        event.stopPropagation();
        return open();
      });
      row.addEventListener("click", open);
      parts.rows.push({ row, link, mark, count, sentMark, choice, rowNote, hint, unindexed });
    });

    if (!several) {
      parts.label = card.createDiv({ cls: "compass-review-label compass-review-note-label" });
      parts.notes = card.createEl("textarea", {
        cls: "compass-review-notes",
        placeholder: "Note on this file (optional)",
        attr: { rows: "3" },
      });
      parts.notes.dataset.field = `notes:${entry.files[0].file}`;
      parts.notes.addEventListener("input", () => {
        entry.states.get(entry.files[entry.index].file).note = parts.notes.value;
        this.refreshCard(entry);
      });
      parts.notesHint = card.createDiv({ cls: "compass-review-need-note" });
    }

    parts.otherSlot = card.createDiv({ cls: "compass-review-this-file-slot" });
    this.placeOther(card, entry, other);

    const feedback = card.createDiv({ cls: "compass-review-feedback-block" });
    feedback.createDiv({ cls: "compass-review-label", text: "Feedback so far" });
    parts.feedback = feedback.createEl("ul", { cls: "compass-review-feedback" });
    parts.feedbackBlock = feedback;

    parts.answered = card.createDiv({ cls: "compass-review-fine compass-review-answered" });
    const foot = card.createDiv({ cls: "compass-review-foot" });
    parts.summary = foot.createDiv({ cls: "compass-review-fine compass-review-summary" });
    parts.openLine = foot.createDiv({ cls: "compass-review-fine compass-review-open" });
    const actions = foot.createDiv({ cls: "compass-review-actions" });
    if (several) {
      parts.approveAll = actions.createEl("button", { cls: "compass-review-approve-all", text: "Approve all" });
      withIcon(parts.approveAll, ICON.approved);
      parts.approveAll.onclick = () =>
        this.sendRows(entry, this.approvableRows(entry), "approved").catch((e) => this.fail("verdict", e));
    } else {
      const approve = actions.createEl("button", { cls: "mod-cta", text: "Approve" });
      parts.approve = approve;
      withIcon(approve, ICON.approved);
      parts.changes = actions.createEl("button", { cls: "compass-review-changes", text: "Needs changes" });
      withIcon(parts.changes, ICON.needsChanges);
      approve.onclick = () => this.verdict(entry, "approved").catch((e) => this.fail("verdict", e));
      parts.changes.onclick = () => {
        if (!this.hasFeedback(entry)) return this.askForNote(entry, entry.files[0].file);
        return this.verdict(entry, "changes").catch((e) => this.fail("verdict", e));
      };
    }
    foot.createDiv({
      cls: "compass-review-fine",
      text: "Project is the folder holding the vault. Session is the first six characters of the Claude Code session id.",
    });
    if (entry.files.length > 1) {
      foot.createDiv({
        cls: "compass-review-fine",
        text: "Approve or Needs changes on a file sends that file at once; the others stay open. A file you sent can be changed until the review closes.",
      });
      foot.createDiv({
        cls: "compass-review-fine",
        text: "Left and right arrow keys move between files when this card has focus.",
      });
    }
    return card;
  }

  // Whether one file carries something the human wrote: a note, or a changed
  // choice or decision on that file.
  fileHasWriting(entry, file) {
    const answers = entry.choiceAnswers.get(file);
    const decisions = entry.decisionAnswers.get(file);
    return (
      entry.states.get(file).note.trim() !== "" ||
      (answers !== undefined && choiceNoteLines(Object.keys(answers).map((choice) => ({ choice })), answers).length > 0) ||
      (decisions !== undefined && decisionNoteLines(Object.keys(decisions).map((id) => ({ id })), decisions).length > 0)
    );
  }

  // Whether one file has something for Claude to act on: writing, or an edit.
  fileHasFeedback(entry, file) {
    return this.fileHasWriting(entry, file) || entry.edited.has(file);
  }

  // Whether every row of a review is sent: a revisable review then stays on
  // the panel as an answered card until it closes.
  settled(entry) {
    return entry.files.every((f) => entry.states.get(f.file).sent || entry.states.get(f.file).moved);
  }

  // Whether another review held here lists `file` among its rows not yet
  // sent: that newer review is where the file's verdict is given now.
  heldElsewhere(entry, file) {
    for (const other of this.pending.values()) {
      if (other !== entry && other.states.has(file) && !other.states.get(file).sent) return true;
    }
    return false;
  }

  // The ids of the questions of the page `file` that have no answer: what the
  // page last reported, else what its notes file held when the card was drawn.
  openIdsOf(entry, file) {
    const rec = entry.pages && entry.pages.get(file);
    if (rec && Array.isArray(rec.openIds)) return rec.openIds;
    return (entry.openIds && entry.openIds.get(file)) || [];
  }

  // Reads each page of a review once and keeps the ids of its questions with no
  // answer, for the pages the walk has not opened.
  async readOpenQuestions(entry) {
    const adapter = this.app.vault.adapter;
    entry.openIds = new Map();
    for (let i = 0; i < entry.files.length; i++) {
      const file = entry.files[i].file;
      if (!isPagePath(file)) continue;
      const fields = pageAnswerFields(await adapter.read(file));
      const text = await this.readNotesText(notesPathFor(entry.path, i));
      const body = text === null ? null : parseObject(text);
      entry.openIds.set(file, openQuestionIds(fields, body ? body.answers : null));
    }
    this.refreshCard(entry);
  }

  // Whether a page of the review starts its change tour when it loads, by the conditions the
  // page layer starts one on (`startTourIfReady` in notes.js): Compass is done, the round (the
  // number of the newest send, 1 before the first) is above `tour_seen`, the page holds the
  // first step of the tour, no note on it is half typed, and a step's note or card is there.
  async holdsStartingTour(entry) {
    const round = Math.max(await this.lastSendNumber(entry), 1);
    for (let i = 0; i < entry.files.length; i++) {
      const file = entry.files[i].file;
      if (!isPagePath(file)) continue;
      const text = await this.readNotesText(notesPathFor(entry.path, i));
      const body = text === null ? null : parseNotesBody(text);
      if (!body || !Array.isArray(body.tour) || body.tour.length === 0 || body.tour_seen >= round) continue;
      // A page whose steps begin on another page waits for the tour to reach it.
      const plan = tourPlanOf(body);
      if (plan[0] !== i && plan.filter((d) => d === i).length === body.tour.length) continue;
      const status = (await this.judgedStatus({ entry })) || body.status;
      if (!status || status.state !== "done") continue;
      const page = await this.app.vault.adapter.read(file);
      const hasCard = (id) => [`"`, `'`].some((q) => page.includes(`data-card-id=${q}${id}${q}`));
      const hasNote = (id) => body.notes.some((n) => n.id === id && !n.deleted);
      const drafts = { ...(isPlain(body.drafts) ? body.drafts : {}) };
      if (body.draft_note && body.draft) drafts[body.draft_note] = body.draft;
      if (Object.entries(drafts).some(([id, words]) => hasNote(id) && typeof words === "string" && words.trim() !== "")) continue;
      if (body.tour.some((s) => (s.note && hasNote(s.note)) || (s.card && hasCard(s.card)))) return true;
    }
    return false;
  }

  // The positions Approve all approves: the rows not yet sent that carry no
  // writing and no open question. A row with writing is the human's answer in progress and stays open.
  approvableRows(entry) {
    const rows = [];
    entry.files.forEach((f, i) => {
      const state = entry.states.get(f.file);
      if (!state.sent && !state.moved && !this.fileHasWriting(entry, f.file) && this.openIdsOf(entry, f.file).length === 0) rows.push(i);
    });
    return rows;
  }

  noteCount(entry) {
    return entry.files.filter((f) => entry.states.get(f.file).note.trim() !== "").length;
  }

  // The choice lines of every plan answered on a card, in the order the
  // answers were first given.
  changedChoiceLines(entry) {
    const lines = [];
    for (const answers of entry.choiceAnswers.values()) {
      lines.push(...choiceNoteLines(Object.keys(answers).map((choice) => ({ choice })), answers));
    }
    return lines;
  }

  // The decision lines of every spec answered on a card, in the order the
  // answers were first given. A Change with a blank note gives none.
  changedDecisionLines(entry) {
    const lines = [];
    for (const answers of entry.decisionAnswers.values()) {
      lines.push(...decisionNoteLines(Object.keys(answers).map((id) => ({ id })), answers));
    }
    return lines;
  }

  hasFeedback(entry) {
    return (
      this.noteCount(entry) > 0 ||
      entry.comments.size > 0 ||
      entry.edited.size > 0 ||
      this.changedChoiceLines(entry).length > 0 ||
      this.changedDecisionLines(entry).length > 0
    );
  }

  // One line per note on a file outside the review, one per changed choice or
  // decision, then one per edited file.
  feedbackItems(entry) {
    return [
      ...[...entry.comments].map(([file, note]) => `${file}: ${note}`),
      ...this.changedChoiceLines(entry),
      ...this.changedDecisionLines(entry),
      ...[...entry.edited].map((file) => `edited: ${file}`),
    ];
  }

  // Brings a card's parts up to date with its review: position, buttons, rows,
  // note field, summary, feedback list and the "Needs changes" gate.
  fillCard(entry, card) {
    const parts = card.compassParts;
    if (!parts || parts.rows.length !== entry.files.length) return;
    const n = entry.files.length;
    const current = entry.files[entry.index];
    if (!entry.openIds) {
      entry.openIds = new Map();
      this.readOpenQuestions(entry).catch((e) => console.warn("[compass-review] the questions of a review could not be read", e));
    }
    parts.question.setText(this.questionOf(entry));
    this.syncPage(entry, card);
    parts.pos.setText(`File ${entry.index + 1} of ${n}`);
    parts.prev.disabled = entry.index === 0;
    parts.next.disabled = entry.index >= n - 1;
    parts.nextUnread.disabled = this.nextUnreadIndex(entry) < 0;

    entry.files.forEach((f, i) => {
      const state = entry.states.get(f.file);
      const { row, link, mark, count, sentMark, choice, rowNote, hint, unindexed } = parts.rows[i];
      link.setText(this.titleOf(f.file));
      this.showUnindexed(unindexed, entry.unindexed.has(f.file));
      mark.setText(state.read ? "read" : "unread");
      setClass(mark, "is-read", state.read);
      setClass(row, "is-current", i === entry.index);
      setClass(row, "is-sent", state.sent);
      count.setText(state.note.trim() ? "1 note" : "no note");
      withIcon(count, ICON.note);
      sentMark.setText(
        state.sent ? `sent: ${state.verdict === "approved" ? "approved" : "needs changes"}` : state.moved ? "moved to a newer review" : ""
      );
      if (state.sent) withIcon(sentMark, state.verdict === "approved" ? ICON.approved : ICON.needsChanges);
      // A sent row stays live until a newer review lists its file; only then
      // is it locked. A row a newer review took over is locked here.
      const settled = state.moved || (state.sent && this.heldElsewhere(entry, f.file));
      setClass(row, "is-locked", settled);
      if (choice) {
        for (const verdict of VERDICTS) {
          setClass(choice[verdict], "is-chosen", state.sent && state.verdict === verdict);
          choice[verdict].setAttribute("aria-pressed", String(state.sent && state.verdict === verdict));
        }
        const stands = (verdict) => state.sent && state.verdict === verdict;
        const noFeedback = !this.fileHasFeedback(entry, f.file);
        const asked = this.openIdsOf(entry, f.file).length;
        choice.approved.disabled = settled || stands("approved") || asked > 0;
        choice.changes.disabled = settled || stands("changes");
        choice.changes.title = choice.changes.disabled ? "" : noFeedback ? "Asks for a note on this file first" : "";
        // `data-needs-note`: a click asks for a note instead of sending.
        choice.changes.dataset.needsNote = String(!choice.changes.disabled && noFeedback);
        choice.approved.title = asked > 0 ? openQuestionWords(asked) : state.sent && !choice.approved.disabled ? "Changes the verdict you sent to approved" : "";
        if (state.sent && !choice.changes.disabled && !noFeedback) choice.changes.title = "Changes the verdict you sent to needs changes";
      }
      if (rowNote) {
        rowNote.readOnly = settled;
        if (rowNote.value !== state.note && document.activeElement !== rowNote) rowNote.value = state.note;
        this.showAsk(entry, f.file, rowNote, hint, settled);
      }
    });

    if (parts.notes) {
      parts.label.setText(`Note on ${this.titleOf(current.file)}`);
      if (parts.notes.dataset.index !== String(entry.index)) {
        parts.notes.dataset.index = String(entry.index);
        parts.notes.value = entry.states.get(current.file).note;
      }
    }

    const read = entry.files.filter((f) => entry.states.get(f.file).read).length;
    const outside = [...entry.comments.values()].filter((note) => note.trim() !== "").length;
    let line = `${read} of ${n} files read, ${plural(this.noteCount(entry), "note")}`;
    if (outside) line += `, ${plural(outside, "note")} on files outside the review`;
    parts.summary.setText(line);
    this.showOpenQuestions(entry, parts);

    parts.feedback.empty();
    const items = this.feedbackItems(entry);
    for (const item of items) parts.feedback.createEl("li", { text: item });
    setClass(parts.feedbackBlock, "is-empty", items.length === 0);
    if (parts.approveAll) {
      parts.approveAll.disabled = this.approvableRows(entry).length === 0;
      parts.approveAll.title = "Approves every file that has no note and has not been sent";
    } else {
      const file = entry.files[0].file;
      const only = entry.states.get(file);
      const stands = (verdict) => only.sent && only.verdict === verdict;
      const elsewhere = only.sent && this.heldElsewhere(entry, file);
      const askedHere = this.openIdsOf(entry, file).length;
      parts.approve.disabled = elsewhere || stands("approved") || askedHere > 0;
      parts.approve.title = askedHere > 0 ? openQuestionWords(askedHere) : "";
      parts.changes.disabled = elsewhere || stands("changes");
      parts.changes.title = !parts.changes.disabled && !this.hasFeedback(entry) ? "Asks for a note first" : "";
      parts.changes.dataset.needsNote = String(!parts.changes.disabled && !this.hasFeedback(entry));
      this.showAsk(entry, file, parts.notes, parts.notesHint, elsewhere);
      for (const verdict of VERDICTS) {
        const b = verdict === "approved" ? parts.approve : parts.changes;
        setClass(b, "is-chosen", stands(verdict));
        b.setAttribute("aria-pressed", String(stands(verdict)));
      }
    }
    const answered = this.settled(entry);
    setClass(card, "is-answered", answered);
    setClass(card, "is-collapsed", answered && entry.expanded !== true);
    parts.answered.setText(answered ? "Answered. A verdict can still be changed until Claude closes this review." : "");
    const approvedCount = entry.files.filter((f) => entry.states.get(f.file).verdict === "approved").length;
    parts.slimText.setText(
      answered ? `Answered: ${this.questionOf(entry)}, ${approvedCount} approved, ${entry.files.length - approvedCount} needs changes` : ""
    );
    parts.toggle.setText(entry.expanded === true ? "Collapse" : "Change");
  }

  // How many questions of the review's pages have no answer, and the first of them as
  // `{index, id}` (the page's position), null with none.
  openQuestionsOf(entry) {
    let count = 0;
    let first = null;
    entry.files.forEach((f, i) => {
      const ids = isPagePath(f.file) ? this.openIdsOf(entry, f.file) : [];
      count += ids.length;
      if (first === null && ids.length) first = { index: i, id: ids[0] };
    });
    return { count, first };
  }

  // The line that names how many questions of the review's pages have no answer, with a
  // link that walks to the first page that holds one and brings its question into view.
  showOpenQuestions(entry, parts) {
    const { count, first } = this.openQuestionsOf(entry);
    parts.openLine.empty();
    if (!count) return;
    parts.openLine.createSpan({ text: openQuestionWords(count) });
    const go = parts.openLine.createEl("a", { text: " Go to the first", href: "#" });
    go.onclick = (event) => {
      if (event && event.preventDefault) event.preventDefault();
      this.showQuestion(entry, first).catch((e) => this.fail("open file", e));
    };
  }

  // Asks for the note a Needs changes click on `file` lacks: nothing is sent,
  // the file's note field is outlined with a line under it, and it takes focus.
  askForNote(entry, file) {
    entry.askedFor = file;
    this.refreshCard(entry);
    for (const leaf of this.app.workspace.getLeavesOfType(PANEL_TYPE)) {
      if (!(leaf.view instanceof ReviewPanelView)) continue;
      const card = Array.from(leaf.view.contentEl.querySelectorAll(".compass-review-card")).find((el) => el.dataset.id === entry.request.id);
      const parts = card && card.compassParts;
      if (!parts) continue;
      const i = entry.files.findIndex((f) => f.file === file);
      const field = parts.notes || (parts.rows[i] && parts.rows[i].rowNote);
      if (field && typeof field.focus === "function") field.focus();
    }
  }

  // The outline and line under a note field while a Needs changes click on its
  // file waits for a note; both go once the file has feedback or is locked.
  showAsk(entry, file, field, hint, locked) {
    const feedback = entry.files.length === 1 ? this.hasFeedback(entry) : this.fileHasFeedback(entry, file);
    if (entry.askedFor === file && (feedback || locked)) entry.askedFor = null;
    const asking = entry.askedFor === file;
    if (field) setClass(field, "is-needed", asking);
    if (hint) hint.setText(asking ? "Write what needs changing, then click Needs changes again" : "");
  }

  // Closes a review the human is done with: writes `<id>.closed` beside its
  // request, as `compass review --close` does, and takes its card off the
  // panel. The answers already sent stay as they are.
  async closeReview(entry) {
    await this.reviewWrite(`close:${entry.path}`, async () => {
      await this.app.vault.adapter.write(closedPathFor(entry.path), "");
      this.dropReview(entry.request.id);
      if (this.pending.size === 0) this.asideOwed = false;
      this.refresh();
    });
  }

  refreshCardIn(root, entry) {
    const card = Array.from(root.querySelectorAll(".compass-review-card")).find((el) => el.dataset.id === entry.request.id);
    if (card) this.fillCard(entry, card);
  }

  // Fills a row's unindexed line: the reload advice and a Reload button that
  // runs Obsidian's "Reload app without saving", or nothing.
  showUnindexed(el, on) {
    if (el.compassOn === on) return;
    el.compassOn = on;
    el.empty();
    if (!on) return;
    el.createSpan({ cls: "compass-review-fine", text: UNINDEXED_TEXT });
    const reload = el.createEl("button", { cls: "compass-review-reload", text: "Reload" });
    reload.onclick = (event) => {
      if (event && event.stopPropagation) event.stopPropagation();
      try {
        this.app.commands.executeCommandById("app:reload");
      } catch (e) {
        this.fail("reload", e);
      }
    };
  }

  refreshCard(entry) {
    for (const leaf of this.app.workspace.getLeavesOfType(PANEL_TYPE)) {
      if (leaf.view instanceof ReviewPanelView) this.refreshCardIn(leaf.view.contentEl, entry);
    }
  }

  // Opens the Compass view panel in the right sidebar when it is not open, and
  // reveals it.
  async openViewPanel() {
    const workspace = this.app.workspace;
    let leaf = workspace.getLeavesOfType(VIEW_TYPE)[0];
    if (!leaf) {
      leaf = workspace.getRightLeaf(false);
      if (!leaf) throw new Error("no right sidebar to hold the view panel");
      await leaf.setViewState({ type: VIEW_TYPE, active: true });
    }
    await workspace.revealLeaf(leaf);
    this.renderViewPanel();
  }

  renderViewPanel() {
    for (const leaf of this.app.workspace.getLeavesOfType(VIEW_TYPE)) {
      if (leaf.view instanceof ViewPanelView) {
        this.drawViewPanel(leaf.view).catch((e) => console.error("[compass-review] view panel failed", e));
      }
    }
  }

  // Draws the view for the markdown file in view. A panel whose drawing would
  // come out the same is left alone, so a note being typed keeps its focus and
  // caret; a plan or spec drawn again gives a focused note its focus, text and
  // caret back. Of two draws in flight only the later one lands. A document an
  // agent's view opened (`view.heldPath`) leaves the drawing in place while it
  // is the file in view.
  async drawViewPanel(view) {
    const seq = ++view.drawSeq;
    const root = view.contentEl;
    const active = this.app.workspace.getActiveFile();
    const file = active && active.extension === "md" ? active : null;
    if (view.heldPath !== null) {
      if (file && file.path === view.heldPath) return;
      view.heldPath = null;
    }
    let text = null;
    if (file) {
      try {
        text = await this.app.vault.adapter.read(file.path);
      } catch (e) {
        text = null;
      }
    }
    if (seq !== view.drawSeq) return;
    const viewPath = text === null ? null : viewScriptOf(text);
    const kind = text === null ? null : viewPath !== null ? "custom" : viewFor(text);
    let script = null;
    if (kind === "custom" && viewScriptAllowed(viewPath)) {
      try {
        script = { source: await this.app.vault.adapter.read(viewPath) };
      } catch (e) {
        script = { error: e };
      }
      if (seq !== view.drawSeq) return;
    }
    view.scriptPath = script ? viewPath : null;
    let ledgerText = null;
    if (kind === "loop") {
      try {
        ledgerText = await this.app.vault.adapter.read(ledgerPathFor(file.path));
      } catch (e) {
        ledgerText = null;
      }
      if (seq !== view.drawSeq) return;
    }
    const entry = file && (kind === "plan" || kind === "spec") ? this.entryFor(file.path) : null;
    const pagePath = file ? file.path.replace(/\.md$/i, ".html") : null;
    let pageText = null;
    if (pagePath && pagePath !== file.path) {
      try {
        pageText = (await this.app.vault.adapter.exists(pagePath)) ? await this.app.vault.adapter.read(pagePath) : null;
      } catch (e) {
        pageText = null;
      }
      if (seq !== view.drawSeq) return;
    }
    const saved = file && kind && kind !== "custom" ? await this.savedChanges(file.path) : null;
    let pipeline = null;
    if (kind === "spec") {
      try {
        const docs = await this.vaultDocuments(file.path, text, () => seq === view.drawSeq);
        if (docs === null) return;
        pipeline = pipelineFor(file.path, docs);
      } catch (e) {
        console.error("[compass-review] reading the pipeline failed", e);
      }
    }
    if (seq !== view.drawSeq) return;
    view.specPath = kind === "spec" ? file.path : null;
    const signature = JSON.stringify([
      file && file.path,
      text === null ? null : textHash(text),
      entry && entry.request.id,
      saved && [saved.id, textHash(saved.diff)],
      pipeline,
      ledgerText === null ? null : textHash(ledgerText),
      script && (script.error ? "unreadable" : textHash(script.source)),
      pageText === null ? null : textHash(pageText),
    ]);
    if (root.dataset.signature === signature) return;
    let pageRec = null;
    if (pageText !== null) {
      const owner = this.entryFor(file.path);
      const at = owner ? owner.files.findIndex((f) => f.file === pagePath) : -1;
      pageRec = this.newPageRecord(at >= 0 ? owner : null, at, pagePath, view);
      try {
        pageRec.doc = await this.pageSrcdoc(pageRec, pageText);
      } catch (e) {
        console.warn(`[compass-review] the page ${pagePath} could not be shown`, e);
        pageRec = null;
      }
      if (seq !== view.drawSeq) return;
    }
    root.dataset.signature = signature;
    const focus = focusedField(root);
    for (const old of view.pageRecords || []) this.dropPage(old);
    view.pageRecords = [];
    root.empty();
    if (pageRec) this.drawViewPage(root, view, pageRec);
    view.chartToken = null;
    const token = (view.runToken = {});
    const changes = saved ? parseChanges(saved.diff, text, file.path) : [];
    if (!file) {
      withIcon(root.createDiv({ cls: "compass-view-note", text: "Open a document to see its view." }), ICON.info);
    } else if (text === null) {
      root.createDiv({ cls: "compass-view-note", text: "This document could not be read." });
    } else if (kind === "custom") {
      this.drawAgentView(root, view, token, file, text, viewPath, script).catch((e) =>
        console.error("[compass-review] drawing the view script failed", e)
      );
    } else if (kind === "plan") {
      this.drawPlanBoard(root, file, text, entry, changes);
      restoreFocus(root, focus);
    } else if (kind === "spec") {
      this.drawSpecView(root, file, text, entry, changes, pipeline);
      restoreFocus(root, focus);
    } else if (kind === "research") {
      this.drawResearchView(root, view, file, text, changes);
    } else if (kind === "loop") {
      await this.drawLoopView(root, view, ledgerText);
    } else {
      const type = typeOf(text);
      root.createDiv({
        cls: "compass-view-note",
        text: type
          ? `Compass has no view for a document of type ${type}.`
          : "This document has no type property, so Compass has no view for it.",
      });
    }
  }

  // The view a document's `view:` property names. `script` is the read of the
  // script ({source} or {error}), null when the path is refused. The script's
  // path stands above its drawing, which goes into its own element; a script
  // that cannot be loaded or run leaves one plain line naming it. The script
  // runs on its own, so a slow one does not hold up the panel. `token` marks
  // the run as the one on the panel: a run whose drawing was replaced draws
  // into an element that is no longer on the panel and adds nothing else, while
  // a redraw that finds nothing changed leaves the run live. A document the
  // script opens with `open` keeps the drawing in view for as long as it is the
  // file in view, so a list of links stays usable; a run that is no longer on
  // the panel, and an `open` of the document already in view, hold nothing.
  async drawAgentView(root, view, token, file, text, viewPath, script) {
    const live = () => view.runToken === token;
    const note = (reason) => {
      if (!live()) return;
      root.createDiv({ cls: "compass-view-note", text: `The view script ${viewPath} ${reason}.` });
    };
    if (script === null) {
      note("is outside the views/ folder, so it was not run");
      return;
    }
    root.createDiv({ cls: "compass-view-script compass-fine", text: viewPath });
    if (script.error) {
      console.error("[compass-review] reading the view script failed", script.error);
      note("could not be read");
      return;
    }
    const el = root.createDiv({ cls: "compass-view-custom" });
    try {
      const draw = loadViewScript(script.source);
      await draw({
        app: this.app,
        file,
        text,
        el,
        open: (path, line) => {
          if (live() && path !== file.path) view.heldPath = path;
          this.openLine(path, line, "open from a view");
        },
      });
    } catch (e) {
      console.error("[compass-review] the view script failed", e);
      if (!live()) return;
      el.remove();
      note(`failed: ${e && e.message ? e.message : e}`);
    }
  }

  // The loop view: a line for skipped ledger lines, then the reading chart and
  // the cost chart. Each chart is drawn by Obsidian's Mermaid into its own
  // element; a draw that was replaced while Mermaid worked (the panel was
  // emptied or redrawn) puts nothing on the panel.
  async drawLoopView(root, view, ledgerText) {
    const token = {};
    view.chartToken = token;
    const el = root.createDiv({ cls: "compass-loop-view" });
    const ledger = parseLedger(ledgerText === null ? "" : ledgerText);
    if (ledger.skipped > 0) {
      el.createDiv({
        cls: "compass-loop-skipped compass-fine",
        text: `${plural(ledger.skipped, "ledger line")} could not be read and ${ledger.skipped === 1 ? "was" : "were"} skipped.`,
      });
    }
    if (ledger.readings.length === 0) {
      el.createDiv({ cls: "compass-view-note", text: "This loop has no run with a reading yet, so there is nothing to chart." });
      return;
    }
    const charts = [];
    for (const kind of ["reading", "cost"]) {
      const chart = el.createDiv({ cls: "compass-loop-chart" });
      chart.dataset.kind = kind;
      charts.push({ kind, chart });
    }
    let id = null;
    try {
      const mermaid = await loadMermaid();
      for (const { kind, chart } of charts) {
        id = `compass-loop-${kind}-${++this.chartSeq}`;
        const { svg } = await mermaid.render(id, loopChartSource(ledger, kind));
        if (view.chartToken !== token) return;
        chart.innerHTML = svg;
      }
    } catch (e) {
      console.error("[compass-review] drawing the loop charts failed", e);
      // A failed render leaves its error element in the page body, named `d<id>`.
      const leftover = id && typeof document.getElementById === "function" ? document.getElementById(`d${id}`) : null;
      if (leftover) leftover.remove();
      if (view.chartToken !== token) return;
      for (const { chart } of charts) chart.remove();
      el.createDiv({ cls: "compass-view-note", text: "The charts could not be drawn." });
    }
  }

  // {id, diff}: the diff `compass review` saved beside the newest pending
  // request of this surface that lists `path`; null when that review has none.
  // The request files in the review folders are read, so the result does not
  // depend on which requests the plugin tracks.
  async savedChanges(path) {
    const adapter = this.app.vault.adapter;
    let found = null;
    for (const dir of REVIEW_DIRS) {
      let files = [];
      try {
        if (await adapter.exists(dir)) files = (await adapter.list(dir)).files;
      } catch (e) {
        console.error("[compass-review] listing the review folder failed", e);
      }
      for (const requestPath of files.filter((f) => f.endsWith(".request.json")).sort()) {
        try {
          if (await adapter.exists(verdictPathFor(requestPath))) continue;
          const request = await this.readRequest(requestPath);
          if (request.surface && request.surface !== SURFACE) continue;
          if (!filesOf(request).some((f) => f.file === path)) continue;
          if (await isAnswered(adapter, requestPath, filesOf(request).length)) continue;
          const diffPath = changesPathFor(requestPath);
          const diff = (await adapter.exists(diffPath)) ? await adapter.read(diffPath) : null;
          if (!found || request.id >= found.id) found = { id: request.id, diff };
        } catch (e) {
          console.error("[compass-review] skipped", requestPath, e);
        }
      }
    }
    return found && found.diff !== null ? found : null;
  }

  // What changed since the human last saw the document: one group per heading
  // that holds a change, each hunk with its rows and a control that opens the
  // document at the hunk's first changed line.
  drawChanges(parent, path, groups) {
    if (groups.length === 0) return;
    const section = parent.createDiv({ cls: "compass-changes" });
    const places = groups.reduce((n, g) => n + g.hunks.length, 0);
    section.createEl("h4", { cls: "compass-board-heading", text: "Changed since you last saw it" });
    section.createDiv({ cls: "compass-fine", text: `${plural(places, "place")} under ${plural(groups.length, "heading")}` });
    for (const group of groups) {
      const box = section.createDiv({ cls: "compass-changes-group" });
      box.createDiv({ cls: "compass-changes-heading", text: group.heading === null ? "Top of the document" : group.heading });
      for (const hunk of group.hunks) {
        const el = box.createDiv({ cls: "compass-change-hunk" });
        const bar = el.createDiv({ cls: "compass-change-bar" });
        bar.createSpan({ cls: "compass-fine", text: `line ${hunk.line}` });
        const open = bar.createEl("button", { cls: "compass-change-open", text: "Open", attr: { title: "Open the document at this change" } });
        open.onclick = () => this.openLine(path, hunk.line, "open change");
        for (const row of hunk.rows) {
          const line = el.createDiv({ cls: `compass-change-row is-${row.kind}` });
          for (const part of row.parts) {
            if (part.changed) line.createSpan({ cls: "compass-change-word", text: part.text });
            else line.appendText(part.text);
          }
        }
      }
    }
  }

  openLine(path, line, what) {
    this.showFile(path, true, { eState: { line: line - 1 } }).catch((e) => this.fail(what, e));
  }

  openTask(path, line) {
    this.openLine(path, line, "open task");
  }

  drawPlanBoard(root, file, text, entry, changes) {
    const tasks = parsePlanTasks(text);
    const { props } = propertiesOf(linesOf(text));
    const board = root.createDiv({ cls: "compass-plan-board" });
    const head = board.createDiv({ cls: "compass-plan-head" });
    head.createSpan({ cls: "compass-plan-title", text: this.titleOf(file.path) });
    if (props.status) head.createSpan({ cls: "compass-chip", text: props.status });
    this.drawChanges(board, file.path, changes);

    if (tasks.length === 0) {
      board.createDiv({ cls: "compass-view-note", text: "This plan has no task lines." });
    } else {
      const counts = { done: 0, ready: 0, waiting: 0, later: 0 };
      for (const t of tasks) counts[t.status]++;
      board.createDiv({
        cls: "compass-plan-sum",
        text: `${counts.done} of ${tasks.length} tasks done, ${counts.ready} ready, ${counts.waiting} waiting, ${counts.later} intent only`,
      });
      const legend = board.createDiv({ cls: "compass-legend" });
      for (const status of Object.keys(STATUS_LABEL)) {
        const item = legend.createSpan({ cls: "compass-legend-item" });
        item.appendText(STATUS_LABEL[status]);
        withIcon(item, STATUS_ICON[status], `is-${status}`);
      }
      this.drawGraph(board, file.path, tasks);
      this.drawTaskTable(board, file.path, tasks);
    }
    if (entry) this.drawChoices(board, entry, file.path, text);
  }

  drawGraph(parent, path, tasks) {
    const layout = layoutGraph(tasks);
    const status = new Map(tasks.map((t) => [t.id, t.status]));
    const scroll = parent.createDiv({ cls: "compass-graph-scroll" });
    const graph = scroll.createDiv({ cls: "compass-graph" });
    graph.style.width = `${layout.width}px`;
    graph.style.height = `${layout.height}px`;
    const svg = graph.createSvg("svg", { cls: "compass-graph-edges", attr: { width: layout.width, height: layout.height } });
    const marker = svg.createSvg("defs").createSvg("marker", {
      attr: { id: "compass-arrow", viewBox: "0 0 8 8", refX: "7", refY: "4", markerWidth: "7", markerHeight: "7", orient: "auto" },
    });
    marker.createSvg("path", { cls: "compass-graph-arrowhead", attr: { d: "M0,0 L8,4 L0,8 z" } });
    for (const lane of layout.lanes) {
      const label = graph.createDiv({ cls: "compass-graph-lane", text: lane.name });
      label.style.top = `${lane.y}px`;
      label.style.height = `${lane.h}px`;
      label.style.width = `${layout.width - 4}px`;
    }
    for (const e of layout.edges) {
      const edge = svg.createSvg("path", {
        cls: "compass-graph-edge" + (status.get(e.from) === "done" ? " is-done" : ""),
        attr: { d: e.path, "marker-end": "url(#compass-arrow)" },
      });
      edge.dataset.from = e.from;
      edge.dataset.to = e.to;
    }
    for (const t of tasks) {
      const p = layout.pos.get(t.id);
      const node = graph.createDiv({ cls: `compass-graph-node is-${t.status}`, attr: { title: `${t.id} ${t.desc}` } });
      node.dataset.id = t.id;
      node.dataset.status = t.status;
      node.style.left = `${p.x}px`;
      node.style.top = `${p.y}px`;
      node.style.width = `${NODE_W}px`;
      node.style.height = `${NODE_H}px`;
      node.createSpan({ cls: "compass-graph-id", text: t.id.replace("TASK-", "") });
      node.createSpan({ cls: "compass-graph-title", text: t.title });
      node.onclick = () => this.openTask(path, t.line);
    }
  }

  drawTaskTable(parent, path, tasks) {
    const scroll = parent.createDiv({ cls: "compass-task-scroll" });
    const table = scroll.createEl("table", { cls: "compass-task-table" });
    const headRow = table.createEl("thead").createEl("tr");
    for (const name of ["Id", "Task", "Wave", "Status", "Depends on"]) headRow.createEl("th", { text: name });
    const body = table.createEl("tbody");
    for (const t of tasks) {
      const row = body.createEl("tr", { cls: `compass-task-row is-${t.status}` });
      row.dataset.id = t.id;
      row.dataset.status = t.status;
      const open = row.createEl("td", { cls: "compass-task-open", text: t.id, attr: { title: "Open this task in the plan" } });
      open.onclick = () => this.openTask(path, t.line);
      row.createEl("td", { text: t.title, attr: { title: t.desc } });
      row.createEl("td", { text: t.wave !== null ? String(t.wave) : t.lane });
      const state = row.createEl("td");
      const chip = state.createSpan({ cls: `compass-chip is-${t.status}`, text: t.status });
      withIcon(chip, STATUS_ICON[t.status], `is-${t.status}`);
      row.createEl("td", { text: t.dependsOn.length ? t.dependsOn.join(", ") : "none" });
    }
  }

  // The answers given to one plan's choices on a review: {choice -> {state,
  // note}}, state "agree" or "change".
  choiceAnswersFor(entry, path) {
    let answers = entry.choiceAnswers.get(path);
    if (!answers) {
      answers = Object.create(null);
      entry.choiceAnswers.set(path, answers);
    }
    return answers;
  }

  // One row per row of the plan's choices table, answered in place so a
  // redraw of the panel keeps what was typed.
  drawChoices(parent, entry, path, text) {
    const choices = parsePlanChoices(text);
    if (choices.length === 0) return;
    const answers = this.choiceAnswersFor(entry, path);
    const box = parent.createDiv({ cls: "compass-choices" });
    box.createEl("h4", { cls: "compass-board-heading", text: "Choices to approve" });
    box.createDiv({
      cls: "compass-fine",
      text: "Agree or change each choice. A changed choice goes to Claude, with your note, in your answer to the review.",
    });
    const table = box.createEl("table", { cls: "compass-choice-table" }).createEl("tbody");
    for (const c of choices) {
      const row = table.createEl("tr", { cls: "compass-choice-row" });
      row.dataset.choice = c.choice;
      const what = row.createEl("td");
      what.createEl("strong", { text: c.choice });
      inline(what.createDiv({ cls: "compass-choice-answer" }), c.answer);
      const act = row.createEl("td", { cls: "compass-choice-actions" });
      const buttons = act.createDiv({ cls: "compass-choice-buttons" });
      const agree = buttons.createEl("button", { text: "Agree" });
      withIcon(agree, ICON.approved);
      const change = buttons.createEl("button", { text: "Change" });
      withIcon(change, ICON.needsChanges);
      const note = act.createEl("textarea", {
        cls: "compass-choice-note",
        placeholder: "What should change?",
        attr: { rows: "2" },
      });
      note.dataset.field = `choice:${path}:${c.choice}`;
      const paint = () => {
        const state = hasOwn(answers, c.choice) ? answers[c.choice].state : "";
        setClass(row, "is-agree", state === "agree");
        setClass(row, "is-change", state === "change");
        setClass(agree, "mod-cta", state === "agree");
        setClass(change, "mod-warning", state === "change");
      };
      const answer = (state, typed) => {
        answers[c.choice] = { state, note: typed };
        paint();
        this.refreshCard(entry);
      };
      const noteNow = () => (hasOwn(answers, c.choice) ? answers[c.choice].note : "");
      note.value = noteNow();
      agree.onclick = () => answer("agree", noteNow());
      change.onclick = () => answer("change", noteNow());
      note.addEventListener("input", () => {
        const state = hasOwn(answers, c.choice) ? answers[c.choice].state : "change";
        answer(state, note.value);
      });
      paint();
    }
  }

  // The answers given to one spec's decisions on a review: {D-NN -> {state,
  // note}}, state "agree" or "change" (or "" for a note typed before an answer).
  decisionAnswersFor(entry, path) {
    let answers = entry.decisionAnswers.get(path);
    if (!answers) {
      answers = Object.create(null);
      entry.decisionAnswers.set(path, answers);
    }
    return answers;
  }

  // The spec as the human wrote it: Problem and Desired Outcome side by side,
  // then one card per decision. While a review of the spec is pending the
  // cards take answers in place, so a redraw of the panel keeps what was typed.
  drawSpecView(root, file, text, entry, changes, pipeline) {
    const spec = parseSpec(text);
    const { props } = propertiesOf(linesOf(text));
    const view = root.createDiv({ cls: "compass-spec-view" });
    const head = view.createDiv({ cls: "compass-doc-head" });
    head.createSpan({ cls: "compass-doc-title", text: this.titleOf(file.path) });
    if (props.status) head.createSpan({ cls: "compass-chip", text: props.status });
    if (pipeline) this.drawPipeline(view, pipeline);
    this.drawChanges(view, file.path, changes);

    const words = view.createDiv({ cls: "compass-spec-words" });
    const part = (label, cls, body, line, none) => {
      const col = words.createDiv({ cls: "compass-spec-col" });
      const name = col.createDiv({ cls: "compass-fine", text: label });
      const quote = col.createDiv({ cls: `compass-spec-quote ${cls}` });
      if (body) {
        prose(quote, body);
        name.addClass("compass-open-line");
        name.onclick = () => this.openLine(file.path, line, "open spec");
      } else quote.createDiv({ cls: "compass-view-note", text: none });
    };
    part("The problem, in your words", "compass-spec-problem", spec.problem, spec.problemLine, "This spec has no Problem section.");
    part("What you asked for", "compass-spec-outcome", spec.desiredOutcome, spec.desiredOutcomeLine, "This spec has no Desired Outcome section.");

    const n = spec.decisions.length;
    view.createEl("h4", { cls: "compass-board-heading", text: `${plural(n, "decision")} recorded` });
    if (spec.decisionState === "could-not-parse") {
      withIcon(
        view.createDiv({
          cls: "compass-view-note",
          text: "Compass could not read every decision in this spec. The cards show the ones it could read.",
        }),
        ICON.warning
      );
    } else if (n === 0) {
      view.createDiv({ cls: "compass-view-note", text: "This spec records no decisions." });
    }
    if (entry && n > 0) {
      view.createDiv({
        cls: "compass-fine",
        text: "Agree or change each decision. A changed decision goes to Claude, with your note, in your answer to the review.",
      });
    }
    const answers = entry ? this.decisionAnswersFor(entry, file.path) : null;
    for (const d of spec.decisions) this.drawDecisionCard(view, d, file.path, entry, answers);
  }

  // The strip of a spec: one chevron per stage (a stage with a document opens
  // it), what waits on the human with an Open button for each, and the tasks
  // that run next, each opening the plan at its line.
  drawPipeline(parent, pipeline) {
    const box = parent.createDiv({ cls: "compass-pipeline" });
    const strip = box.createDiv({ cls: "compass-pipe-strip" });
    for (const s of pipeline.stages) {
      const stage = strip.createDiv({ cls: `compass-pipe-stage is-${s.state}` });
      stage.dataset.key = s.key;
      stage.dataset.state = s.state;
      const name = stage.createDiv({ cls: "compass-pipe-name", text: s.name });
      withIcon(name, STAGE_ICON[s.state]);
      stage.createDiv({ cls: "compass-pipe-line", text: s.line });
      if (s.path) {
        stage.addClass("is-link");
        stage.onclick = () => this.showFile(s.path, true).catch((e) => this.fail("open stage", e));
      }
    }

    const waits = box.createDiv({ cls: "compass-pipe-waits" });
    withIcon(waits.createDiv({ cls: "compass-pipe-label", text: "Waits on you" }), ICON.waitingOnYou);
    if (pipeline.waits.length === 0) waits.createDiv({ cls: "compass-fine", text: "Nothing: every approval is given." });
    for (const w of pipeline.waits) {
      const row = waits.createDiv({ cls: "compass-pipe-wait" });
      row.createSpan({ text: w.text });
      const open = row.createEl("button", { cls: "mod-cta", text: "Open" });
      open.onclick = () => this.showFile(w.path, true).catch((e) => this.fail("open document", e));
    }

    const next = box.createDiv({ cls: "compass-pipe-next" });
    next.createDiv({ cls: "compass-pipe-label", text: "Next for Claude" });
    if (pipeline.next.length === 0) next.createDiv({ cls: "compass-fine", text: "No task is ready." });
    for (const t of pipeline.next.slice(0, PIPE_NEXT_SHOWN)) {
      const row = next.createDiv({ cls: "compass-pipe-task compass-open-line" });
      row.dataset.id = t.id;
      row.createEl("strong", { text: t.id });
      row.appendText(` ${t.title}`);
      row.onclick = () => this.openTask(t.path, t.line);
    }
    const hidden = pipeline.next.length - PIPE_NEXT_SHOWN;
    if (hidden > 0) next.createDiv({ cls: "compass-fine", text: `and ${plural(hidden, "more task")} ready` });
  }

  drawDecisionCard(parent, d, path, entry, answers) {
    const card = parent.createDiv({ cls: "compass-decision-card" });
    card.dataset.id = d.id;
    const top = card.createDiv({ cls: "compass-decision-top" });
    const id = top.createSpan({ cls: "compass-decision-id", text: d.id, attr: { title: "Open this decision in the spec" } });
    id.onclick = () => this.openLine(path, d.line, "open decision");
    for (const tag of d.tags) top.createSpan({ cls: "compass-chip", text: tag });
    if (!d.trackable && d.tags.length === 0) top.createSpan({ cls: "compass-chip", text: "builder discretion" });
    inline(card.createDiv({ cls: "compass-decision-text" }), d.text);
    if (!entry) return;

    const act = card.createDiv({ cls: "compass-decision-actions" });
    const buttons = act.createDiv({ cls: "compass-choice-buttons" });
    const agree = buttons.createEl("button", { text: "Agree" });
    withIcon(agree, ICON.approved);
    const change = buttons.createEl("button", { text: "Change" });
    withIcon(change, ICON.needsChanges);
    const note = act.createEl("textarea", {
      cls: "compass-decision-note",
      placeholder: "What should change? A note is needed to change a decision.",
      attr: { rows: "2" },
    });
    note.dataset.field = `decision:${path}:${d.id}`;
    let hint = null;
    let needNote = false;
    const stateNow = () => (hasOwn(answers, d.id) ? answers[d.id].state : "");
    const paint = () => {
      const state = stateNow();
      setClass(card, "is-agree", state === "agree");
      setClass(card, "is-change", state === "change");
      setClass(agree, "mod-cta", state === "agree");
      setClass(change, "mod-warning", state === "change");
      if (needNote && !hint) {
        hint = act.createDiv({ cls: "compass-decision-need-note", text: "Write what should change, then choose Change." });
      } else if (!needNote && hint) {
        hint.remove();
        hint = null;
      }
    };
    const answer = (state) => {
      answers[d.id] = { state, note: note.value };
      needNote = false;
      paint();
      this.refreshCard(entry);
    };
    note.value = hasOwn(answers, d.id) ? answers[d.id].note : "";
    agree.onclick = () => answer("agree");
    change.onclick = () => {
      if (note.value.trim() === "") {
        needNote = true;
        paint();
        this.refreshCard(entry);
      } else answer("change");
    };
    note.addEventListener("input", () => {
      if (hasOwn(answers, d.id)) answers[d.id].note = note.value;
      else answers[d.id] = { state: "", note: note.value };
      needNote = stateNow() === "change" && note.value.trim() === "";
      paint();
      this.refreshCard(entry);
    });
    paint();
  }

  // Bars of findings per section, a filter per confidence level, then one row
  // per shown finding; a click on a row opens the document at the finding.
  drawResearchView(root, view, file, text, changes) {
    const findings = parseResearchFindings(text);
    const { props } = propertiesOf(linesOf(text));
    const wrap = root.createDiv({ cls: "compass-research-view" });
    const head = wrap.createDiv({ cls: "compass-doc-head" });
    head.createSpan({ cls: "compass-doc-title", text: this.titleOf(file.path) });
    if (props.status) head.createSpan({ cls: "compass-chip", text: props.status });
    head.createSpan({ cls: "compass-fine", text: plural(findings.length, "finding") });
    this.drawChanges(wrap, file.path, changes);
    if (findings.length === 0) {
      wrap.createDiv({ cls: "compass-view-note", text: "This document has no finding tables." });
      return;
    }

    const sections = countFindingsBySection(findings);
    const widest = Math.max(...sections.map((s) => s.total));
    const bars = wrap.createDiv({ cls: "compass-section-bars" });
    for (const s of sections) {
      const row = bars.createDiv({ cls: "compass-section-bar" });
      for (const k of ["total", ...CONFIDENCES]) row.dataset[k] = String(s[k]);
      row.dataset.section = s.name;
      row.createSpan({ cls: "compass-section-name", text: s.name.replace(/\s*\(axis[^)]*\)$/, ""), attr: { title: s.name } });
      const track = row.createSpan({ cls: "compass-section-track" });
      track.style.width = `${Math.max(8, Math.round((s.total / widest) * 100))}%`;
      for (const c of [...CONFIDENCES, "other"]) {
        if (!s[c]) continue;
        const bit = track.createSpan({ cls: `compass-section-part compass-conf-${c}`, attr: { title: `${s[c]} ${c === "other" ? "unrated" : c}` } });
        bit.style.flexGrow = String(s[c]);
      }
      row.createSpan({ cls: "compass-section-n", text: String(s.total) });
    }

    if (!view.confOn.has(file.path)) view.confOn.set(file.path, { high: true, medium: true, low: true });
    const on = view.confOn.get(file.path);
    const controls = wrap.createDiv({ cls: "compass-research-controls" });
    const buttons = CONFIDENCES.map((c) => {
      const b = controls.createEl("button", { cls: `compass-conf-filter compass-conf-${c}`, text: c });
      b.dataset.conf = c;
      b.onclick = () => {
        on[c] = !on[c];
        paint();
      };
      return b;
    });
    const count = controls.createSpan({ cls: "compass-fine" });
    const list = wrap.createDiv({ cls: "compass-finding-rows" });
    const paint = () => {
      buttons.forEach((b) => setClass(b, "is-on", on[b.dataset.conf]));
      const shown = filterFindings(findings, CONFIDENCES.filter((c) => on[c]));
      count.setText(`${shown.length} of ${findings.length} shown`);
      list.empty();
      for (const f of shown) this.drawFindingRow(list, file.path, f);
      if (shown.length === 0) list.createDiv({ cls: "compass-view-note", text: "No finding matches these filters." });
    };
    paint();
  }

  drawFindingRow(parent, path, f) {
    const row = parent.createDiv({ cls: "compass-finding-row", attr: { title: "Open this finding in the document" } });
    row.dataset.n = String(f.n);
    row.onclick = () => this.openLine(path, f.line, "open finding");
    const top = row.createDiv({ cls: "compass-finding-top" });
    top.createSpan({ cls: "compass-finding-n", text: String(f.n) });
    const level = CONFIDENCES.length - CONFIDENCES.indexOf(f.conf);
    const pips = top.createSpan({ cls: `compass-pips compass-conf-${f.conf || "none"}`, attr: { title: f.conf ? `confidence ${f.conf}` : "no confidence given" } });
    for (let i = 0; i < CONFIDENCES.length; i++) {
      pips.createSpan({ cls: "compass-pip" + (f.conf && i < level ? " is-on" : "") });
    }
    inline(top.createSpan({ cls: "compass-finding-text" }), f.text);
    if (f.grade) top.createSpan({ cls: "compass-chip", text: `weight ${f.grade}` });
    if (f.confNote && f.confNote.toLowerCase() !== f.conf) {
      row.createDiv({ cls: "compass-fine", text: `Confidence: ${f.confNote}` });
    }
    if (f.evidence) inline(row.createDiv({ cls: "compass-finding-evidence compass-fine" }), f.evidence);
  }

  // On a sent one-document review, the other verdict sends a revision.
  async verdict(entry, verdict) {
    if (entry.sending) return;
    if (entry.files.length === 1 && entry.request.revisable === true && entry.states.get(entry.files[0].file).sent) {
      return this.reviseRow(entry, 0, verdict);
    }
    if (verdict === "changes" && !this.hasFeedback(entry)) return;
    if (verdict === "approved" && entry.files.some((f) => this.openIdsOf(entry, f.file).length > 0)) return;
    entry.sending = true;
    try {
      await this.reviewWrite(`answer:${entry.path}`, () => this.sendVerdict(entry, verdict));
    } finally {
      entry.sending = false;
    }
  }

  // Sends `verdict` for the rows at `rows` (positions) of a several-document
  // review. A row already sent is left out, and a "changes" row needs a note,
  // an edit or a changed choice. The other rows stay open.
  // A single sent row given the other verdict sends a revision instead.
  async sendRows(entry, rows, verdict) {
    if (entry.sending || entry.files.length < 2 || !VERDICTS.includes(verdict)) return;
    if (rows.length === 1 && Number.isInteger(rows[0]) && entry.files[rows[0]] && entry.states.get(entry.files[rows[0]].file).sent) {
      return this.reviseRow(entry, rows[0], verdict);
    }
    const open = [...new Set(rows)]
      .filter((i) => Number.isInteger(i) && i >= 0 && i < entry.files.length && !entry.states.get(entry.files[i].file).sent && !entry.states.get(entry.files[i].file).moved)
      .sort((a, b) => a - b);
    if (open.length === 0) return;
    if (verdict === "changes" && !open.every((i) => this.fileHasFeedback(entry, entry.files[i].file))) return;
    if (verdict === "approved" && open.some((i) => this.openIdsOf(entry, entry.files[i].file).length > 0)) return;
    entry.sending = true;
    try {
      await this.reviewWrite(`answer:${entry.path}`, () => this.writeRows(entry, open, verdict));
    } finally {
      entry.sending = false;
    }
  }

  // Sends `verdict` as a revision of the sent row at `i`, when it differs from
  // the verdict the row stands at, the row is not settled in a newer review,
  // and a "changes" verdict has a note, an edit or a changed choice to go
  // with it.
  async reviseRow(entry, i, verdict) {
    const file = entry.files[i].file;
    const state = entry.states.get(file);
    if (!state.sent || state.verdict === verdict || this.heldElsewhere(entry, file)) return;
    const feedback = entry.files.length === 1 ? this.hasFeedback(entry) : this.fileHasFeedback(entry, file);
    if (verdict === "changes" && !feedback) return;
    entry.sending = true;
    try {
      await this.reviewWrite(`revision:${entry.path}:${i}`, () => this.writeRevision(entry, i, verdict));
    } finally {
      entry.sending = false;
    }
  }

  // Writes revision `k` of the row at `i` as `<id>.revision.<i>.<k>.json`, `k`
  // one past the highest revision of that row on disk. Nothing is written for
  // a review that was withdrawn or answered in the meantime, and it leaves the
  // panel.
  async writeRevision(entry, i, verdict) {
    const { request, path } = entry;
    const adapter = this.app.vault.adapter;
    await this.saveListed(entry);
    const choiceLines = await this.choiceLinesFor(entry);
    for (const [file, lines] of await this.decisionLinesFor(entry)) choiceLines.set(file, [...(choiceLines.get(file) || []), ...lines]);
    if (!(await adapter.exists(path))) {
      this.dropReview(request.id);
      if (this.pending.size === 0) this.asideOwed = false;
      this.refresh();
      new Notice("This review was withdrawn - nothing was sent");
      return;
    }
    if (this.pending.get(request.id) !== entry) return;
    if (await isClosed(adapter, path, request)) {
      this.dropReview(request.id);
      this.refresh();
      new Notice(request.revisable === true ? "This review is closed - nothing was sent" : "This review was already answered - nothing was sent");
      this.settleAside(entry);
      return;
    }
    const numbers = (await revisionAnswers(adapter, path)).filter((r) => r.i === i).map((r) => r.k);
    let k = numbers.length > 0 ? Math.max(...numbers) + 1 : 1;
    while (await adapter.exists(revisionPathFor(path, i, k))) k += 1;
    const answer = { ...this.buildPartialAnswer(entry, [i], verdict, choiceLines), revision: k };
    if (entry.files.length === 1) answer.notes = answer.files[0].note || "";
    await adapter.write(revisionPathFor(path, i, k), JSON.stringify(answer, null, 2));
    entry.states.get(entry.files[i].file).verdict = verdict;
    for (const [file, note] of entry.comments) entry.carriedComments.set(file, note);
    this.refresh();
    new Notice(verdict === "approved" ? "Changed to approved - sent to Claude" : "Changed to needs changes - sent to Claude");
  }

  // The choice lines of each file with a changed choice, in the order of the
  // file's table as it reads now: Map(file -> lines). Every changed choice
  // yields a line, so this agrees with hasFeedback.
  async choiceLinesFor(entry) {
    const out = new Map();
    for (const [file, answers] of entry.choiceAnswers) {
      if (!Object.values(answers).some((a) => a.state === "change")) continue;
      let choices = [];
      try {
        choices = parsePlanChoices(await this.app.vault.adapter.read(file));
      } catch (e) {
        choices = [];
      }
      // A changed choice whose row has left the table is still sent, after
      // the rows that remain.
      const rest = Object.keys(answers).map((choice) => ({ choice }));
      out.set(file, choiceNoteLines([...choices, ...rest], answers));
    }
    return out;
  }

  // The decision lines of each file with an answer, in the order of the spec
  // as it reads now: Map(file -> lines). A changed decision whose card has left
  // the spec is still sent, after the rest.
  async decisionLinesFor(entry) {
    const out = new Map();
    for (const [file, answers] of entry.decisionAnswers) {
      let decisions = [];
      try {
        decisions = parseSpec(await this.app.vault.adapter.read(file)).decisions;
      } catch (e) {
        decisions = [];
      }
      const lines = decisionNoteLines(decisions, answers);
      if (lines.length > 0) out.set(file, lines);
    }
    return out;
  }

  // The answer to the documents at `rows` (positions, ascending) of a
  // several-document review whose other documents stay open: the same shape as
  // the whole answer, `files` listing only these documents, each with its
  // `index`. `verdict` is the one every row is sent with. Notes on outside files
  // go out once; `edited` lists the answered documents typed in.
  buildPartialAnswer(entry, rows, verdict, choiceLines = new Map()) {
    const files = rows.map((i) => {
      const f = entry.files[i];
      const state = entry.states.get(f.file);
      const item = { file: f.file, read: state.read, verdict, index: i };
      const note = joinChoiceNote(state.note.trim(), choiceLines.get(f.file) || []);
      if (note) item.note = note;
      return item;
    });
    const answered = new Set(files.map((f) => f.file));
    return {
      id: entry.request.id,
      file: files[0].file,
      verdict,
      notes: files
        .filter((f) => f.note)
        .map((f) => `${baseName(f.file)}: ${f.note}`)
        .join("\n"),
      comments: [...entry.comments]
        .filter(([file, note]) => entry.carriedComments.get(file) !== note)
        .map(([file, note]) => ({ file, note: note.trim() })),
      edited: [...entry.edited].filter((file) => answered.has(file)),
      files,
      at: new Date().toISOString(),
    };
  }

  // The answer: one `files` entry per listed document, in request order, when
  // the review lists several; a review of one document keeps its note as
  // `notes`. `choiceLines` (Map(file -> lines)) joins the note of its file.
  buildAnswer(entry, verdict, choiceLines = new Map()) {
    const { request } = entry;
    const answer = {
      id: request.id,
      file: entry.files[0].file,
      verdict,
      notes: "",
      comments: [...entry.comments].map(([file, note]) => ({ file, note: note.trim() })),
      edited: [...entry.edited],
      at: new Date().toISOString(),
    };
    if (entry.files.length === 1) {
      const only = entry.files[0].file;
      answer.notes = joinChoiceNote(entry.states.get(only).note, choiceLines.get(only) || []);
      return answer;
    }
    answer.files = entry.files.map((f) => {
      const state = entry.states.get(f.file);
      const item = { file: f.file, read: state.read, verdict };
      const note = joinChoiceNote(state.note.trim(), choiceLines.get(f.file) || []);
      if (note) item.note = note;
      return item;
    });
    answer.notes = answer.files
      .filter((f) => f.note)
      .map((f) => `${baseName(f.file)}: ${f.note}`)
      .join("\n");
    return answer;
  }

  // Saves the listed editors, so Compass reads what the human sees.
  async saveListed(entry) {
    const listed = new Set(entry.files.map((f) => f.file));
    for (const leaf of this.app.workspace.getLeavesOfType("markdown")) {
      if (leaf.view instanceof MarkdownView && leaf.view.file && listed.has(leaf.view.file.path)) {
        await leaf.view.save();
      }
    }
  }

  // Obsidian steps aside once no review is left waiting on an answer (every
  // card left is an answered one), when any review answered since the window
  // was raised arrived without focus; a pending set that empties by
  // withdrawal clears the debt instead. A review with no recorded
  // arrival (found at start-up) follows its request's `return`.
  settleAside(entry) {
    const owes = entry.arrivedUnfocused === undefined ? !!entry.request.return : entry.arrivedUnfocused;
    this.asideOwed = this.asideOwed || owes;
    if ([...this.pending.values()].every((e) => this.settled(e)) && this.asideOwed) {
      this.asideOwed = false;
      this.stepAside();
    }
  }

  // Writes the answer for the rows `open` of a several-document review:
  // `<id>.verdict.json` when it covers every document and nothing was sent
  // before, else `<id>.verdict.<n>.json`. The review leaves the panel once
  // every document is sent.
  async writeRows(entry, open, verdict) {
    const { request, path } = entry;
    const adapter = this.app.vault.adapter;
    await this.saveListed(entry);
    const choiceLines = await this.choiceLinesFor(entry);
    for (const [file, lines] of await this.decisionLinesFor(entry)) choiceLines.set(file, [...(choiceLines.get(file) || []), ...lines]);
    if (!(await adapter.exists(path))) {
      this.dropReview(request.id);
      if (this.pending.size === 0) this.asideOwed = false;
      this.refresh();
      new Notice("This review was withdrawn - nothing was sent");
      return;
    }
    if (this.pending.get(request.id) !== entry) return;
    const taken = await answeredPositions(adapter, path, entry.files.length);
    if ((await adapter.exists(verdictPathFor(path))) || open.some((i) => taken.has(i))) {
      this.dropReview(request.id);
      this.refresh();
      new Notice("This review was already answered - nothing was sent");
      this.settleAside(entry);
      return;
    }
    const sentBefore = entry.files.some((f) => entry.states.get(f.file).sent);
    const whole = !sentBefore && open.length === entry.files.length;
    const target = whole ? verdictPathFor(path) : partialPathFor(path, open[0]);
    const answer = whole ? this.buildAnswer(entry, verdict, choiceLines) : this.buildPartialAnswer(entry, open, verdict, choiceLines);
    await adapter.write(target, JSON.stringify(answer, null, 2));
    for (const i of open) {
      const state = entry.states.get(entry.files[i].file);
      state.sent = true;
      state.verdict = verdict;
    }
    for (const [file, note] of entry.comments) entry.carriedComments.set(file, note);
    if (this.settled(entry) && request.revisable !== true) this.dropReview(request.id);
    this.refresh();
    new Notice(verdict === "approved" ? "Approved - sent to Claude" : "Changes requested - sent to Claude");
    if (!this.pending.has(request.id) || this.settled(entry)) this.settleAside(entry);
  }

  async sendVerdict(entry, verdict) {
    const { request, path } = entry;
    // Flush the human's edits before Compass reads the files.
    await this.saveListed(entry);
    const choiceLines = await this.choiceLinesFor(entry);
    for (const [file, lines] of await this.decisionLinesFor(entry)) choiceLines.set(file, [...(choiceLines.get(file) || []), ...lines]);
    if (!(await this.app.vault.adapter.exists(path))) {
      this.dropReview(request.id);
      if (this.pending.size === 0) this.asideOwed = false;
      this.refresh();
      new Notice("This review was withdrawn - nothing was sent");
      return;
    }
    if (this.pending.get(request.id) !== entry) return;
    await this.app.vault.adapter.write(verdictPathFor(path), JSON.stringify(this.buildAnswer(entry, verdict, choiceLines), null, 2));
    // A revisable review stays as an answered card; any other one leaves.
    if (request.revisable === true) {
      for (const f of entry.files) {
        const state = entry.states.get(f.file);
        state.sent = true;
        state.verdict = verdict;
      }
      for (const [file, note] of entry.comments) entry.carriedComments.set(file, note);
    } else {
      this.dropReview(request.id);
    }
    this.refresh();
    new Notice(verdict === "approved" ? "Approved - sent to Claude" : "Changes requested - sent to Claude");
    this.settleAside(entry);
  }
}

module.exports = CompassReview;
module.exports.verdictPathFor = verdictPathFor;
module.exports.unionMessages = unionMessages;
module.exports.claimNoteIds = claimNoteIds;
module.exports.mergeNotes = mergeNotes;
module.exports.holdsNotes = holdsNotes;
module.exports.notesForFrame = notesForFrame;
module.exports.parsePlanTasks = parsePlanTasks;
module.exports.pipelineFor = pipelineFor;
module.exports.parsePlanChoices = parsePlanChoices;
module.exports.viewFor = viewFor;
module.exports.parseLedger = parseLedger;
module.exports.loopChartSource = loopChartSource;
module.exports.choiceNoteLines = choiceNoteLines;
module.exports.joinChoiceNote = joinChoiceNote;
module.exports.parseSpec = parseSpec;
module.exports.parseResearchFindings = parseResearchFindings;
module.exports.countFindingsBySection = countFindingsBySection;
module.exports.filterFindings = filterFindings;
module.exports.decisionNoteLines = decisionNoteLines;
module.exports.changesPathFor = changesPathFor;
module.exports.parseChanges = parseChanges;
