"""`compass review <file>... [--why <path>=<line>]... [--title T] [--timeout S]
[--no-wait]`, `compass review <file>... [--why <path>=<line>]... [--title T]
--read-only` and `compass review --status [<id> [--json]]`,
`compass review --status --all [--json]`, `compass review --wait <id>`,
`compass review --cancel <id>`, `compass review --close <id>`,
`compass review --reply <id> <note> <text>`,
`compass review --progress <id> working|done <text> [--step K --of M]`,
`compass review --tour <id> <steps.json>`,
`compass review --propose-move <id> <note> <card-id>`,
`compass review --install`,
`compass review --editor <name>` and
`compass review --serve [--port N] [--detach | --stop]` - put documents in
front of the human in a visual md interface and wait for the verdict.

`review <file>...` writes one request (see `reviewlib`) for the files in the
order given, delivers it to the review surface selected for the vault (see
`reviewlib.selected_surface` and `review_surfaces`), and waits. Every file must be committed or ignored by git, sit in the same
`.compass` vault and the same git repository, and be shown by the same
surface; the first file that fails names the refusal. On the browser surface
every `.md` record must be given with the `.html` page of the same folder and
name (the page `compass deck build` writes); a record without one is refused
before any request is written. A repeated path counts once. With several
files the request also carries `session` (the `CLAUDE_CODE_SESSION_ID` value,
empty when unset), `project` (the name of the folder holding the vault) and,
per file, an optional one-line reason given by `--why <path>=<line>`,
repeatable. A one-file request carries none of these,
and `--why` needs several files.

When the surface writes the verdict, it prints the verdict JSON, then
one `comment <file>: <note>` line per note the human left on another file,
one `edited <file>` line per file the human changed, and, for a several-file
review, one `file <path> approved|changes read|unread [note: <note>]` line per listed
file in request order (the word after the path is the file's own `verdict`,
the top-level verdict when the entry has none; a file the answer does not mark
counts as unread; a file renamed during the review prints under its new path,
ending `(renamed from <old path>)`), then a
`--- changes since <short sha> ---` line followed by `git diff <sha>` for the
reviewed files and the files the verdict lists as edited, one `changed <path>`
line per other file that differs from `<sha>`, and one `untracked <path>` line
per untracked file, and the current text of the documents under a
`--- <file> as the human left it ---` line each: the one file of a one-file review, and in a several-file review
only the files with a note or an edit, in request order. The caller thus
reads the human's notes and edits and every change made during the review.
`<sha>` is the commit the request was sent at, recorded in the request as
`commit`.

In a several-file review the human answers each document on its own, and the
waiter ends as soon as one answer arrives. It prints that answer as above
(`file` lines, notes, edits and the changes report for the answered documents
only; the verdict JSON is the surface's `<id>.verdict.<n>.json`, whose `files`
entries also carry `index`, the document's 0-based position) and then, while
other documents are unanswered or their answer is not yet handed on, one line
`still open <id>: <path>, <path>` naming them in request order. Handing an
answer on writes the empty `<id>.verdict.<n>.taken` beside it. The unanswered
documents stay open in the same request, and the documents already answered
are no longer under review. An answer to every document at once is the
`<id>.verdict.json` described above. A one-file review ends on its one answer.

While the review is open (see `reviewlib`) the human may change a verdict he
sent; the surface writes it as `<id>.revision.<i>.<k>.json`. A waiter hands a
revision on as one line `revised <path>: <old> -> <new>`, `<old>` being the
verdict last handed on for that document and `<new>` the one it has now,
followed by the revision printed the way an answer to that one document is
(verdict JSON, `comment` and `edited` lines, its `file` line with the new
note, the changes report and, with a note or an edit, the document's text).
Several revisions of one document not yet handed on print as one, from the
verdict last handed on to the newest. A waiter hands on the next answer and
then every revision not yet handed on, so a revision written as the review
closes is not left behind. Handing a revision on writes the empty
`<id>.revision.<i>.<k>.taken` beside it. The `still open` line names every
document whose current verdict no waiter has handed on yet (unanswered, or
with an answer or revision not handed on); once the review is closed and
everything is handed on, no `still open` line follows.

Every request `compass review` writes without `--read-only` carries `"revisable": true`, so the
review stays open after every document is answered, until `--close`, later
requests for all of its documents, or 24 hours after the newest answer or
revision, once every answer is taken, close it (the rule is in `reviewlib`).
Sending a request for a document writes `<id>.closed` beside every open, fully
answered revisable request that lists it and whose other documents are all
approved and taken. A one-file answer handed on gets `<id>.verdict.taken`.

`compass review <file>... --read-only [--why <path>=<line>]... [--title T]` puts a
page in front of the human that asks nothing: the files follow the same rules,
the request carries `"read_only": true` and no `revisable`, and the command
prints `requested <id> <file> <address>`, the address
`http://127.0.0.1:<port>/r/<id>/<token>` of its bar (left out when the review
service did not start), and exits 0 at once, with no
waiter, no acknowledgement wait and no `waiting:` line. Only the browser surface
shows such a page: with another surface selected, or none, nothing is written,
stderr reads `not shown: a page to read opens in the browser (compass review
--editor web)` and the exit is 1. The review bar of a page to read has no
Approve this document, Needs changes, Finish review or Edit here, the page is
served without the note layer, and its one control, Close, writes `<id>.closed`.
The review counts as answered from the moment it is written (see `reviewlib`):
`--status <id>` shows `verdict: none (to read)`, the `--status` list gives it a
`reading` line while it is open, and `--wait <id>` on it exits 1. It closes on Close, on `--close <id>`,
when a later request lists one of its documents, or 24 hours after its request.
A page to read never withdraws, replaces or lends notes to a review that asks for an
answer. `--read-only` goes with files, `--why` and `--title` only: with `--timeout`,
`--no-wait` or any separate-run option the command exits 1 with the usage line.

`compass review --wait <id> [--timeout S]` waits on the same request again:
it prints the next answer or revision not yet handed on, in the same form and
with the same exit codes, and ends the same way, so the caller runs it after
acting on each answer. On a revisable review with every answer handed on it
waits for the next revision, and it ends with `closed <id>` (exit 0) once the
review closes with nothing left to hand on, at once when it already is. An id
that names no review, or a closed several-file review that is not revisable
with nothing left to hand on, prints a message on stderr and exits 1.

`compass review --close <id>` closes the review by writing the empty
`<id>.closed` beside its request; nothing is removed. Its waiters end with
`closed <id>` and the surface drops the review. A review with a document the
human has not answered stays open: the command names those documents on
stderr and exits 1. An id that names no review prints a message on stderr and
exits 1.

Notes travel through the files beside the request (the shapes are in
`reviewlib`). A waiter that finds a send (`<id>.send.<n>.json`) whose
document's notes file is whole hands it on and ends, the review staying open:
`sent <id> <n>: <file>: <N> open notes`, then per open note, in the order
of the page (by slide, then the mark's top, then its left), a line
`note <note-id> <kind> card "<card title>": "<quoted text>"` (a verdict note
with a confidence has it after the kind: `note n3 good (sure) card ...`) and an
indented line with the note's last message; then, when answers changed since the previous
send, one block: `answers <id> send <n>: <K> changed of <M>` and a line
`<answer-id> <choice|-> <JSON string>` for each changed answer in page order
(a verdict prints the block `answers <id> verdict: <M> of <M>` with every
answer); it writes `<id>.send.<n>.taken`. A send
whose notes file is not yet whole stays for a later look. An answer or a
revision is handed on first. With a verdict or an answer, one
`note ...` line per note of the answered documents that is not deleted
follows the printed documents (a resolved note ends `(resolved)`); a notes
file that stays unreadable gets one line `notes and answers not shown: <why>`,
and a review with no notes file prints as before.

Compass's side: `--reply <id> <note> <text>` adds a message from Compass to
the note; `--progress <id> working|done <text> [--step K --of M]` stores the
status in every notes file of the review (a send round ends at `done`), or
in `<id>.progress.json` for a review with no notes file whose human asked for
changes, whose closed page then says Compass is preparing the next version;
`--tour <id> <steps.json>` stores the steps, a JSON list of `{"note"?, "card"?,
"text"}`, each naming the note it answers, the card of a review page it changed,
or both; the page's tour moves to each step's card or note, across the review's
documents, and the whole tour is refused when a step runs past two sentences or
names a note or card the review does not hold;
a new review of a document an earlier review listed starts with that review's
tour, which a stored tour replaces, and `--progress <id> done` on such a review
is refused until a tour is stored for it;
`--propose-move <id> <note> <card-id>` asks in the note whether it should move,
leaving its anchor. Each exits 0 when written and 1, with a message on stderr
and nothing changed, for an unknown review or note, a state other than
working or done, a refused tour, or done on a revision with no tour stored.

A new review of a document still unanswered in a several-document review
moves only that document: `<id>.moved.<i>` marks it settled there, and the
review's other documents stay open. When that document is the only one the
older review still waits on, the human answered none of its documents and no
send of his notes is waiting to be handed on, the older review is withdrawn
like a one-document request.

A document goes out when it is committed, and a document git ignores goes out
as it is, since an ignored path has no commit of its own and cannot acquire
one the normal way; the request then records HEAD as the commit its report
diffs against. One with uncommitted changes, one untracked and not ignored,
one outside a git repository, a repository with no commits, and a machine
without git all print `not configured: <why>`.

The first stdout line is always one of:
  `requested <id> <file>`   the request went out (a page to read adds `<address>`)
  `not configured: <why>`   nothing was sent; ask in the terminal instead

The line `review_prefers: markdown` in the vault's `meta/plugin.yaml` records
that a human chose a Markdown editor; it decides the selected surface, whatever
`review_editor` says. With the line, a review goes to the Markdown editor
`review_editor` names, else the first one ready without installing anything,
else the first one that can be installed. Without it, a review of a document
inside `.compass` opens in the browser (`web`). A machine with no browser,
even with `review_editor: web`, and a document outside `.compass`, which the
browser cannot show, go to the editor `review_editor` names, else the first
Markdown editor (Obsidian, VS Code, Cursor) that shows it, else print
`not configured: <why>`. The selected
surface's add-on is checked, and installed when it can be, before a request is
written; a check or install that fails prints `not configured: <why>`, with
the step only the human can take when there is one.

The request goes to the `.compass` vault that holds the documents. A new
request for a document already waiting withdraws the older request, several
files or not, whose waiter ends with `withdrawn <id>`.

When a listed document was listed by an earlier request in the vault, the
request is joined by `<id>.changes.diff` in `tmp/review/`: `git diff <sha> --
<file>` for each listed document that differs from the commit its own latest
earlier request was sent at, joined in listed order. It is saved before
`requested` prints, so the surface can show what changed since the human last
saw the document. A first review and an unchanged document add nothing; with
nothing to add there is no file. Withdrawing the request, by `--cancel` or by
a newer request for the same document, removes it.

A surface that takes a request up writes an empty `<id>.seen` file beside it.
When neither the verdict nor `<id>.seen` exists `ACK_SECONDS` (60) after the
request went out, the add-on is probably not loaded in the running editor, and
the waiter prints one line, once, and keeps waiting:
`waiting: <surface label> has not picked up review <id> yet; <fix>`, `<fix>`
being one line from the surface (`unconfirmed_fix`) saying how to get it
loaded. The line is printed only while the request file exists and `<id>.seen`
does not. The request stays on disk, and an editor that loads later, a day or
a week on, claims it and shows it. Once `<id>.seen` exists no such line is
printed.

`--no-wait` returns after the request line and does not watch for `.seen`.
The wait has no limit, claimed or not: the human may answer hours or days
later. Only a verdict, a withdrawal (`--cancel` or a newer request for the
same document) or `--timeout S` ends it; `--timeout S` bounds the whole wait
and prints `timeout <id>` when it runs out. `--status`
prints one `pending <id> <file>` line per request still waiting, the first
file followed by `(+N more)` when the request lists N more, and by the address
`http://127.0.0.1:<port>/r/<id>/<token>` of its review bar while the service runs.
After them it prints one `reading <id> <file>` line per open page to read, in
the same form.
`--status <id>` prints the state of that review, answered or not, as the
state list (`machine.js`) names it: a `review <id>` line, one `<part>: <state>
(<label>)` line for the lifecycle, the send and the next version, one `verdict
<file>: <state>` line per document, a line for each live part (`agent`,
`connection`, `page`, `tab`), an `allowed:` line naming the actions the review's
files allow and a `refused <action>: <reason>` line for each they refuse. A
live part reads `unknown: no service` when no review service answers; with one
running, the service says what it holds (`connection`, `tab` and a count of
open pages) and the rest reads `unknown` with the reason. `--json` prints the
state as one JSON object, its live parts and a `service` object beside them. An
id that names no review prints a message on stderr and exits 1.
`--status --all` prints the reviews of every project on this machine, from any
folder: for each project a line with its name, its folder and, when the folder is
not there or does not answer, that state, one
`waiting <id> <question> (<age>)` line per review that waits on the human, one
`ended <id> <question> (<age>)` line per review that is over and was answered in
the last 4 weeks, at most 10, one `done <date> <text>` line per task finished in
them, at most 10, and the count, when there are any, of the answered reviews that
are not over.
`--json` prints the list as the machine's review service gives it (the shape is
in `reviewmachine.read_home_list`). The service is started when none runs; when
none starts, one line on stderr says why and the exit is 1. `--all` goes with no
review id.
`--cancel <id>` withdraws that pending request (removes its request file),
which ends its waiter with `withdrawn <id>` and clears the review in the
surface; an id that is not pending prints a message on stderr.
`--install` runs every surface's install, printing one `<surface>: <what was
done>` line each. `--install --selected` is what an update does: the editors
that install their extension once per user (VS Code, Cursor) are left alone
unless they are the project's selected editor. A surface may need a step only
the human can take, such as turning community plugins on in Obsidian;
`compass doctor` names it.

`--serve` runs the note service (`reviewserve`): it serves each `.html` page of
an open review with the note layer added, so a page opens in any browser with
its notes saved into the review files and Compass's replies, status and tour
sent to it as they are written. `--serve [--port N]` runs it in this terminal;
`--port N` is the first port tried (default 8770, or `COMPASS_REVIEW_PORT` when set; the first free one from it
upward is taken). `--serve --detach [--port N]` starts it in a background
process, with no input or output of its own, and returns once it answers.
`--serve --stop` ends the running one with its secret. A start prints the
service's address `http://127.0.0.1:<port>` and, for each open review, one
line `<review id> "<title>": <bar address>`, the address being
`.../r/<id>/<token>`: the review bar (Approve, Needs changes, Done, state line)
that holds the review's pages, the address a human opens. A page opened alone
as the top window goes to its review's bar. A start that finds a running
service starts nothing and prints the same. The service needs a `.compass` vault (exit 1 without one)
and no other mode, file or option except `--port`, `--detach` and `--stop`.

With `COMPASS_REVIEW_SERVICE=rust` set, `--serve`, `--editor web` and a send use
the machine's one service (`reviewmachine.start`): `--serve` attaches this
project to it, starting it when none answers, prints the same lines and returns,
whatever `--port` and `--detach` say, and `--stop` releases this project alone.
A send or `--serve` from a later copy of Compass replaces the service, which
serves each project again on its port; `--serve --restart` replaces it with the
caller's copy at once, whichever is later, or starts one. `--serve --stop --all`
stops the whole service, and the next start serves its projects again.
Without that value, each project has its own Python service, and `--restart`
exits 1.

`--editor <name>` makes `<name>` (`web`, `obsidian`, `vscode`, `cursor`) the
editor the project's reviews open in: it writes or replaces the top-level
`review_editor` line in `.compass/meta/plugin.yaml`, leaving every other line
as it is, and prepares that editor for the project, printing one line for
what was done. A Markdown editor (`obsidian`, `vscode`, `cursor`) also writes
the line `review_prefers: markdown` beside it, the record that the project's
human prefers a Markdown editor to the browser; `web` removes that line. For
`web` that starts the note service, and reviews then open in your browser as
`<service address>/r/<id>/<token>`; on a machine with no browser they open in
the first Markdown editor that shows the document. For Obsidian that gives
`.compass` a `.obsidian/` folder when no vault holds the project and installs
and enables the plugin; Obsidian's own vault list is not edited. When Obsidian
does not list the vault yet, the last line is the one step only the human can take: `In Obsidian: Open folder
as vault, <path>, then turn on Compass Review`. A name that is not a review
editor exits 1 and changes nothing; an editor that could not be prepared exits 1
with the setting written.

Exit 0 on a verdict, on `closed <id>`, on `--no-wait`, `--status`, `--cancel`,
`--close`, `--install`, `--editor` and a `--serve` that ran, started or stopped
the service; 1 when not configured, on timeout, on a withdrawn request, on a
usage error, on a `--cancel` of an id that is not pending, on a `--close` of an
id that names no review, on a `--wait` of an
id with no answer left to hand on, on an `--editor` name that is not a review
editor, or when `--status`, `--cancel`, `--close`, `--wait`, `--install` or
`--editor` finds no `.compass` vault; never 2. `--wait` on a one-file review
that is not revisable prints its answer again.
"""

import contextlib
import json
import os
import re
import sys
import time
from pathlib import Path

import dirwatch
import reviewlib
import vaultlib

# The pause after a change, so the files one action writes are read once.
SETTLE_SECONDS = 0.005
# The time past a review's age at which the waiter looks at it again.
AGE_MARGIN_SECONDS = 0.2
# The files of a review that hold nothing for its waiter: locks, the marks of
# its owner's turns and files still being written.
QUIET_SUFFIXES = (".lock", ".tmp", ".owner", ".turn", ".woke", ".settled")
ACK_SECONDS = 60
# What a terminal takes as a command: ESC [ ... letter, ESC ] ... BEL or ESC \,
# and ESC with one letter. One letter from \x90 to \x9f stands for ESC and the next.
ESCAPE_SEQUENCES = re.compile(r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
                              r"|(?:\x1b[]PX^_]|[\x90\x98\x9d-\x9f])[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)"
                              r"|\x1b[ -/]*[0-~]")
CONTROL_LETTERS = re.compile("[\x00-\x1f\x7f-\x9f]")
NOT_SHOWN = "a page to read opens in the browser (compass review --editor web)"

USAGE = ("usage: compass review <file>... [--why <path>=<line>]... [--title T] [--timeout S] [--no-wait]\n"
         "       compass review <file>... [--why <path>=<line>]... [--title T] --read-only\n"
         "       compass review --status [<id> [--json]]\n"
         "       compass review --status --all [--json]\n"
         "       compass review --wait <id> [--timeout S]\n"
         "       compass review --cancel <id>\n"
         "       compass review --close <id>\n"
         "       compass review --reply <id> <note> <text>\n"
         "       compass review --progress <id> <working|done> <text> [--step K --of M]\n"
         "       compass review --tour <id> <steps.json>\n"
         "       compass review --propose-move <id> <note> <card-id>\n"
         "       compass review --install [--selected]\n"
         "       compass review --editor <web|obsidian|vscode|cursor>\n"
         "       compass review --serve [--port N]\n"
         "       compass review --serve --detach [--port N]\n"
         "       compass review --serve --restart\n"
         "       compass review --serve --stop [--all]\n")


def _parse(args):
    opts = {"files": [], "whys": [], "title": None, "timeout": None, "wait": True,
            "status": False, "status_id": None, "json": False, "install": False, "cancel": None, "rewait": None, "close": None,
            "editor": None, "selected": False, "reply": None, "progress": None,
            "tour": None, "propose": None, "step": None, "of": None,
            "serve": False, "detach": False, "stop": False, "restart": False, "all": False, "port": None, "read_only": False}
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--status":
            opts["status"] = True
            if i + 1 < len(args) and not args[i + 1].startswith("--"):
                i += 1
                opts["status_id"] = args[i]
        elif arg == "--json":
            opts["json"] = True
        elif arg == "--install":
            opts["install"] = True
        elif arg == "--selected":
            opts["selected"] = True
        elif arg == "--cancel":
            if i + 1 >= len(args):
                raise ValueError("--cancel needs a request id")
            i += 1
            opts["cancel"] = args[i]
        elif arg == "--close":
            if i + 1 >= len(args):
                raise ValueError("--close needs a request id")
            i += 1
            opts["close"] = args[i]
        elif arg == "--wait":
            if i + 1 >= len(args):
                raise ValueError("--wait needs a request id")
            i += 1
            opts["rewait"] = args[i]
        elif arg in ("--reply", "--progress", "--tour", "--propose-move"):
            width = {"--reply": 3, "--progress": 3, "--tour": 2, "--propose-move": 3}[arg]
            if i + width >= len(args):
                raise ValueError(f"{arg} needs {width} values")
            key = {"--reply": "reply", "--progress": "progress", "--tour": "tour",
                   "--propose-move": "propose"}[arg]
            opts[key] = args[i + 1:i + 1 + width]
            i += width
        elif arg in ("--step", "--of"):
            if i + 1 >= len(args):
                raise ValueError(f"{arg} needs a number")
            i += 1
            try:
                opts[arg[2:]] = int(args[i])
            except ValueError:
                raise ValueError(f"{arg} needs a whole number, got {args[i]!r}")
        elif arg in ("--serve", "--detach", "--stop", "--restart", "--all"):
            opts[arg[2:]] = True
        elif arg == "--read-only":
            opts["read_only"] = True
        elif arg == "--port":
            if i + 1 >= len(args):
                raise ValueError("--port needs a port number")
            i += 1
            try:
                opts["port"] = int(args[i])
            except ValueError:
                raise ValueError(f"--port needs a whole number, got {args[i]!r}")
            if not 0 < opts["port"] < 65536:
                raise ValueError("--port is a number from 1 to 65535")
        elif arg == "--editor":
            if i + 1 >= len(args):
                raise ValueError("--editor needs an editor name")
            i += 1
            opts["editor"] = args[i]
        elif arg == "--no-wait":
            opts["wait"] = False
        elif arg in ("--title", "--timeout", "--why"):
            if i + 1 >= len(args):
                raise ValueError(f"{arg} needs a value")
            i += 1
            if arg == "--title":
                opts["title"] = args[i]
            elif arg == "--why":
                opts["whys"].append(args[i])
            else:
                try:
                    opts["timeout"] = float(args[i])
                except ValueError:
                    raise ValueError(f"--timeout needs a number of seconds, got {args[i]!r}")
                if opts["timeout"] <= 0:
                    raise ValueError("--timeout must be more than 0")
        elif arg.startswith("--"):
            raise ValueError(f"unknown flag {arg}")
        else:
            opts["files"].append(arg)
        i += 1
    modes = [opts["status"], opts["install"], opts["cancel"] is not None, opts["rewait"] is not None,
             opts["editor"] is not None, opts["close"] is not None, opts["reply"] is not None,
             opts["progress"] is not None, opts["tour"] is not None, opts["propose"] is not None,
             opts["serve"]]
    if sum(modes) > 1:
        raise ValueError("--status, --cancel, --close, --install, --wait, --editor, --reply, --progress, "
                         "--tour, --propose-move and --serve are separate runs")
    if opts["status"] and opts["files"]:
        raise ValueError("--status takes one review id")
    if opts["status_id"] is not None and opts["all"]:
        raise ValueError("--status takes one review id or --all")
    if opts["json"] and not (opts["status"] and (opts["status_id"] is not None or opts["all"])):
        raise ValueError("--json goes with --status <id> or --status --all")
    if (opts["detach"] or opts["stop"] or opts["restart"] or opts["port"] is not None) and not opts["serve"]:
        raise ValueError("--detach, --stop, --restart and --port go with --serve")
    if opts["all"] and not (opts["stop"] or opts["status"]):
        raise ValueError("--all goes with --stop or --status")
    if opts["serve"] and (opts["files"] or opts["whys"] or opts["title"] is not None or opts["timeout"] is not None
                          or not opts["wait"] or opts["selected"] or opts["step"] is not None
                          or opts["of"] is not None):
        raise ValueError("--serve takes --port, --detach, --restart and --stop only")
    if opts["stop"] and (opts["detach"] or opts["restart"] or opts["port"] is not None):
        raise ValueError("--stop takes no other option")
    if (opts["step"] is not None or opts["of"] is not None) and opts["progress"] is None:
        raise ValueError("--step and --of go with --progress")
    if opts["rewait"] is not None and (opts["files"] or opts["whys"] or opts["title"] is not None or not opts["wait"]):
        raise ValueError("--wait takes the request id and --timeout only")
    if opts["selected"] and not opts["install"]:
        raise ValueError("--selected goes with --install")
    if opts["read_only"] and (any(modes) or opts["timeout"] is not None or not opts["wait"]):
        raise ValueError("--read-only takes files, --why and --title only")
    if not any(modes) and not opts["files"]:
        raise ValueError("name the file to review")
    return opts


def _one_line(text):
    return " ".join(text.split()) if isinstance(text, str) else ""


def _key(name):
    """The identity of a file named on the command line: its resolved,
    case-normalized path."""
    return os.path.normcase(str(Path(name).resolve()))


def _reasons(files, whys):
    """`{_key(file): one-line reason}` from the `--why <path>=<line>`
    values. A value names the file it belongs to by the path as given on the
    command line or as it resolves; the path ends at the `=` that follows it,
    so a reason may contain `=`."""
    reasons = {}
    for raw in whys:
        for given in sorted(files, key=len, reverse=True):
            matched = next((name for name in (given, str(Path(given).resolve()))
                            if raw.startswith(name + "=")), None)
            if matched:
                reasons[_key(given)] = _one_line(raw[len(matched) + 1:])
                break
        else:
            raise ValueError(f"--why needs <path>=<line> with a path among the files, got {raw!r}")
    return reasons


def get_address(vault, review_id):
    """The address of the review bar of `review_id`, after one space, or ""
    when no review service of `vault` answers."""
    import reviewserve

    info = reviewserve.find_running(vault, takes_fixed=True)
    return "" if info is None else _format_address(info, review_id)


def _format_address(info, review_id):
    import reviewserve

    return f" {reviewserve.service_address(info)}/r/{review_id}/{reviewserve.token_for(info['secret'], review_id)}"


def _list_reviews(vault):
    """One `pending <id> <file>` line per request still waiting, then one
    `reading <id> <file>` line per open page to read, each ending with the
    address of its review bar while the service runs."""
    import reviewserve

    rows = [("pending", request) for request in reviewlib.pending(vault)]
    rows += [("reading", request) for request in reviewlib.list_pages_to_read(vault)]
    info = reviewserve.find_running(vault, takes_fixed=True) if rows else None
    for word, request in rows:
        extra = len(reviewlib.request_files(request)) - 1
        more = f" (+{extra} more)" if extra > 0 else ""
        review_id = request.get("id")
        address = ""
        if info is not None and isinstance(review_id, str):
            address = _format_address(info, review_id)
        print(f"{word} {review_id} {request.get('file')}{more}{address}")
    return 0


def _live_parts(state, vault, review_id):
    """`(live, why, service)` for the live parts of a review: `live` maps each
    part to its state, `why` to the words that follow `unknown`, and `service`
    describes the review service that was asked."""
    import reviewserve

    live, why = dict(state["live"]), {}
    info = reviewserve.find_running(vault, takes_fixed=True)
    if info is None:
        return live, {part: "no service" for part in live}, {"running": False}
    held = reviewserve.request_state(info, review_id)
    if held is None:
        return live, {part: "the service did not answer" for part in live}, {"running": True, "answered": False}
    tabs, pages = held.get("tabs", 0), held.get("pages", 0)
    given = held.get("live") if isinstance(held.get("live"), dict) else {}
    for part in live:
        live[part] = given.get(part, "unknown")
    why["agent"] = "not recorded"
    why["connection"] = "no page open"
    why["page"] = f"its own state is held by the page ({pages} page{'' if pages == 1 else 's'} open)" if pages else "no page open"
    why["tab"] = f"{tabs} tabs open" if tabs > 1 else "no tab open"
    return live, why, {"running": True, "tabs": tabs, "pages": pages}


def _state_lines(state, live, why, service, labels):
    lines = [f"review {state['id']}"]
    for part in ("lifecycle", "send", "answer", "next"):
        name = state["parts"][part]
        lines.append(f"{part}: {name} ({labels.get(f'{part}.{name}', name)})")
    if state.get("read_only"):
        lines.append("verdict: none (to read)")
    else:
        for document in state["parts"]["verdict"]:
            lines.append(f"verdict {document['file']}: {document['state']}")
    for part, name in live.items():
        if name == "unknown":
            lines.append(f"{part}: unknown: {why.get(part, 'not held by the service')}")
        elif part == "tab":
            lines.append(f"tab: {name} ({service['tabs']} tab open)")
        else:
            lines.append(f"{part}: {name}")
    lines.append("allowed: " + (", ".join(state["allowed"]) or "none"))
    lines += [f"refused {action}: {reason}" for action, reason in state["refused"].items()]
    return lines


def _status(review_id=None, as_json=False):
    try:
        vault = vaultlib.find_vault_root()
    except FileNotFoundError:
        print("no .compass vault found")
        return 1
    if review_id is None:
        return _list_reviews(vault)
    found = reviewlib.find_request(vault, review_id)
    if found is None:
        sys.stderr.write(f"compass review: no review with id {review_id!r}\n")
        return 1
    try:
        state = reviewlib.review_state(found[0], found[1])
        labels = {f"{s['part']}.{s['id']}": s["label"] for s in reviewlib.load_machine()["states"]}
    except reviewlib.MachineError as exc:
        sys.stderr.write(f"compass review: {exc}\n")
        return 1
    live, why, service = _live_parts(state, vault, review_id)
    if as_json:
        print(json.dumps({**state, "live": live, "service": service}))
    else:
        print("\n".join(_state_lines(state, live, why, service, labels)))
    return 0


def _status_all(as_json):
    """`--status --all`: print the reviews of every project."""
    import reviewmachine
    import reviewprojects

    # Adds the projects that `projects.json` lacks; the service reads only that file.
    try:
        reviewprojects.read()
    except (OSError, ValueError, RuntimeError) as error:
        reviewmachine.log(f"the project list is not brought up to date: {error}")
    listed, why = reviewmachine.read_home_list()
    if listed is None:
        sys.stderr.write(f"compass review: no list of every project: {_one_line(why)}\n")
        return 1
    print(json.dumps(listed) if as_json else "\n".join(_list_lines(listed, time.time())))
    return 0


def _list_lines(listed, now):
    """The text of `--status --all`, without the control letters of a name, a
    title or a task."""
    lines = []
    for project in listed["projects"]:
        state = "" if project["state"] == "present" else f" ({project['state']})"
        lines.append(f"{project['name']} {project['path']}{state}")
        lines += [f"  waiting {row['id']} {row['question']} ({_age(now - row['sent'])})" for row in project["waiting"]]
        lines += [f"  ended {row['id']} {row['question']} ({_age(now - row['answered_at'])})"
                  for row in project["ended"]]
        lines += [f"  done {row['date']} {row['text']}" for row in project["tasks"]]
        if project["answered"]:
            lines.append(f"  answered and not over: {project['answered']}")
    return [_strip_controls(line) for line in lines] or ["no project is listed"]


def _strip_controls(text):
    """`text` on one line, without its escape sequences and control letters."""
    return CONTROL_LETTERS.sub(" ", ESCAPE_SEQUENCES.sub("", text))


def _age(seconds):
    """How long ago, in the largest whole unit."""
    for unit, length in (("day", 86400), ("hour", 3600), ("minute", 60)):
        count = int(seconds // length)
        if count >= 1:
            return f"{count} {unit}{'s' if count > 1 else ''} ago"
    return "now"


def _cancel(request_id):
    try:
        vault = vaultlib.find_vault_root()
    except FileNotFoundError:
        sys.stderr.write("compass review: no .compass vault found\n")
        return 1
    if not reviewlib.cancel(vault, request_id):
        sys.stderr.write(f"compass review: no pending review with id {request_id!r}\n")
        return 1
    return 0


def _close(request_id):
    try:
        vault = vaultlib.find_vault_root()
    except FileNotFoundError:
        sys.stderr.write("compass review: no .compass vault found\n")
        return 1
    try:
        waiting = reviewlib.close(vault, request_id)
    except reviewlib.FileUnreadable as error:
        sys.stderr.write(f"compass review: review {request_id} stays open: {error}\n")
        return 1
    if waiting is None:
        sys.stderr.write(f"compass review: no review with id {request_id!r}\n")
        return 1
    if waiting:
        sys.stderr.write(f"compass review: review {request_id} stays open; the human has not "
                         f"answered {', '.join(map(_one_line, waiting))}\n")
        return 1
    return 0


def _print_carried(verdict):
    for comment in verdict.get("comments", []):
        if isinstance(comment, dict):
            print(f"comment {_one_line(comment.get('file', ''))}: {_one_line(comment.get('note', ''))}")
    for path in verdict.get("edited", []):
        if isinstance(path, str):
            print(f"edited {_one_line(path)}")


def _marks(verdict):
    """`{file: (read, note, verdict)}` from a verdict's `files` list; an entry
    without its own `verdict` takes the top-level one."""
    return {entry["file"]: (entry["read"], entry.get("note") or "", entry.get("verdict") or verdict["verdict"])
            for entry in verdict.get("files") or []}


def _walked(documents, verdict, surface_root, covered=None):
    """The request's documents as the answer left them: `(rel, path, old_rel)`
    per listed file, in request order. A listed file that no longer exists,
    where the answer's entry at the same place names a different file that
    does, was renamed during the review; it takes the entry's path, with its
    request name as `old_rel`. Every other file keeps its own, `old_rel`
    None. An answer to some documents only (`covered`, the set of their
    positions) walks just those, each matched to the entry carrying its
    position."""
    entries = verdict.get("files") or []
    walked = []
    for i, (rel, path) in enumerate(documents):
        if covered is not None:
            if i not in covered:
                continue
            entry = next((e for e in entries if isinstance(e, dict) and e.get("index") == i), None)
        else:
            entry = entries[i] if i < len(entries) else None
        name = entry.get("file") if isinstance(entry, dict) else None
        moved = Path(surface_root) / name if isinstance(name, str) and name != rel else None
        if moved is not None and not Path(path).exists() and moved.is_file():
            walked.append((name, moved, rel))
        else:
            walked.append((rel, path, None))
    return walked


def _print_file_lines(walked, marks, top):
    for rel, _, old_rel in walked:
        read, note, word = marks.get(rel, (False, "", top))
        suffix = f" note: {_one_line(note)}" if _one_line(note) else ""
        renamed = f" (renamed from {old_rel})" if old_rel else ""
        print(f"file {rel} {word} {'read' if read else 'unread'}{suffix}{renamed}")


def _print_changes(root, commit, show, skip):
    for line in reviewlib.changes_since(root, commit, show, skip):
        print(line)


def _print_document(rel, path, newline):
    """Print the document under its header; True when what was printed ends
    on a line break."""
    print(f"--- {rel} as the human left it ---")
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"(the document can no longer be read: {exc})")
        return True
    print(text, end="")
    if newline and text and not text.endswith("\n"):
        print()
        return True
    return not text or text.endswith("\n")


def _note_line(note):
    """`note <id> <kind> card "<card>": "<quote>"`; a note with a confidence
    has it after the kind, in brackets: `note n3 good (sure) card ...`."""
    anchor = note.get("anchor") if isinstance(note.get("anchor"), dict) else {}
    confidence = reviewlib.note_confidence(note)
    return (f'note {_one_line(note.get("id", ""))} {_one_line(note.get("kind", ""))} '
            + (f"({confidence}) " if confidence else "")
            + f'card "{_one_line(anchor.get("card", ""))}": "{_one_line(anchor.get("quote", ""))}"')


def _last_message(note):
    last = note["messages"][-1]
    return f"  {_one_line(last.get('author', ''))}: {_one_line(last.get('text', ''))}"


def _page_of(documents, index):
    """The text of the page at position `index` of `documents`, "" for none."""
    return _page_text(documents[index][1]) if 0 <= index < len(documents) else ""


def _read_notes_to_print(request_path, index):
    """`(notes body or None, why it cannot be read or None)` of the document at
    `index`, waited for as for a decision: what is printed is marked handed on."""
    try:
        with reviewlib.deciding():
            return reviewlib.read_notes(reviewlib.notes_path(request_path, index)), None
    except reviewlib.FileUnreadable as error:
        return None, error


def _print_note_lines(found, documents, after_break=True):
    """One `note` line per note that is not deleted, for each document
    position of `found`, `{index: _read_notes_to_print(...)}`, that has a whole
    notes file, in the page's order (`reviewlib.notes_in_page_order`); a resolved
    note ends `(resolved)`. One line names a notes file that stays unreadable.
    Nothing is printed for a review with no notes file."""
    for index, (body, unread) in found.items():
        lines = [] if unread is None else [f"notes and answers not shown: {unread}"]
        for note in reviewlib.notes_in_page_order(reviewlib.shown_notes(body), _page_of(documents, index)) if body else []:
            lines.append(_note_line(note) + (" (resolved)" if note.get("resolved") else ""))
        for line in lines:
            if not after_break:
                print()
                after_break = True
            print(line)


def _page_text(path):
    """The text of a page document, "" for any other document or one that
    cannot be read."""
    if not str(path).lower().endswith(".html"):
        return ""
    try:
        return Path(path).read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _print_answers(request_id, found, documents):
    """The answers block of a verdict: every answer the notes files of `found`
    (see `_print_note_lines`) hold, after a first line
    `answers <id> verdict: <M> of <M>`. Nothing is printed when none is held."""
    held = []
    for index, (body, _) in found.items():
        if body is not None and 0 <= index < len(documents):
            held += reviewlib.held_answers(body, _page_text(documents[index][1]))
    if held:
        print(f"answers {request_id} verdict: {len(held)} of {len(held)}")
        for answer_id, answer in held:
            print(reviewlib.answer_line(answer_id, answer))


def _shown_paths(verdict, documents, root, surface_root):
    """The repository-relative paths whose full diff is printed: the request's
    documents and the verdict's `edited` entries, which are relative to
    `surface_root`, the review surface's root."""
    shown = reviewlib.repo_paths(root, root, [str(path) for _, path in documents])
    edited = reviewlib.repo_paths(root, surface_root, verdict.get("edited", []))
    return shown + [path for path in edited if path not in shown]


def _print_answer(request, verdict, documents, root, vault, surface_root, covered=None):
    request_path = reviewlib.review_dir(vault) / f"{request['id']}.request.json"
    print(json.dumps(verdict, indent=2))
    _print_carried(verdict)
    several = len(documents) > 1
    marks = _marks(verdict)
    walked = _walked(documents, verdict, surface_root, covered) if several else [(r, p, None) for r, p in documents]
    if several:
        _print_file_lines(walked, marks, verdict["verdict"])
    answered = documents if covered is None else [documents[i] for i in sorted(covered)]
    shown = answered + [(rel, path) for rel, path, old_rel in walked if old_rel]
    _print_changes(root, request["commit"], _shown_paths(verdict, shown, root, surface_root),
                   reviewlib.review_dir(vault))
    indexes = sorted(covered) if covered is not None else range(len(documents))
    found = {index: _read_notes_to_print(request_path, index) for index in indexes}
    if not several:
        clean = _print_document(request["file"], documents[0][1], newline=False)
        _print_note_lines(found, documents, clean)
        _print_answers(request["id"], found, documents)
        return
    edited = {path for path in verdict.get("edited", []) if isinstance(path, str)}
    for rel, path, _ in walked:
        if _one_line(marks.get(rel, (False, "", ""))[1]) or rel in edited:
            _print_document(rel, path, newline=True)
    _print_note_lines(found, documents)
    _print_answers(request["id"], found, documents)


def _next_answer(request, request_path, several):
    """`(verdict, covered, marker)` for the earliest answer no waiter has
    handed on, else None. `covered` is the set of positions a partial answer
    covers, None for the whole `<id>.verdict.json`; `marker` is the file to
    write once the answer is printed, None for a one-file answer to a request
    that is not revisable, which every wait prints."""
    several = several or reviewlib.is_revisable(request)
    whole = reviewlib.verdict_path(request_path)
    whole_marker = reviewlib.taken_path(request_path, None)
    if whole.exists() and not (several and whole_marker.exists()):
        verdict = reviewlib.read_json(whole)
        if reviewlib.valid_verdict(verdict, request):
            return verdict, None, whole_marker if several else None
    for n, verdict in reviewlib.partial_verdicts(request_path, request):
        marker = reviewlib.taken_path(request_path, n)
        if not marker.exists():
            return verdict, reviewlib.covered_indexes(verdict), marker
    return None


def _revision_groups(request_path, request):
    """`[(index, old, new, verdict, markers)]`, one per document with a
    revision no waiter has handed on, by position: `old` is the verdict the
    waiters last handed on for it (its answer's, or the last revision handed on
    before the new ones), `new` and `verdict` the newest revision's word and
    body, `markers` the `.taken` files of the revisions it stands for."""
    first = reviewlib.answer_verdicts(request_path, request)
    by_index = {}
    for index, _, verdict, path in reviewlib.revisions(request_path, request):
        by_index.setdefault(index, []).append((verdict, reviewlib.marker_of(path)))
    groups = []
    for index, items in sorted(by_index.items()):
        old = first[index]
        pending = []
        for verdict, marker in items:
            word = verdict["files"][0].get("verdict") or verdict["verdict"]
            if marker.exists() and not pending:
                old = word
            else:
                pending.append((verdict, marker, word))
        if pending:
            groups.append((index, old, pending[-1][2], pending[-1][0], [marker for _, marker, _ in pending]))
    return groups


def _print_revision(request, group, documents, root, vault, surface_root):
    index, old, new, verdict, _ = group
    print(f"revised {documents[index][0]}: {old} -> {new}")
    covered = {index} if len(documents) > 1 else None
    _print_answer(request, verdict, documents, root, vault, surface_root, covered)


def _print_open(request, request_path, documents):
    """One line naming the documents whose current answer no waiter has handed
    on: unanswered, answered but not handed on, or with a revision not handed
    on. Nothing is printed once the review is closed."""
    handed = reviewlib.handed_indexes(request_path, request) - reviewlib.untaken_revisions(request_path, request)
    handed |= reviewlib.moved_indexes(request_path, request)
    waiting = [rel for i, (rel, _) in enumerate(documents) if i not in handed]
    if waiting and Path(request_path).exists():
        print(f"still open {request['id']}: {', '.join(waiting)}", flush=True)


def _hand_on(request, request_path, documents, root, vault, surface_root):
    """Print and mark handed on the earliest answer no waiter has handed on,
    then every revision no waiter has handed on. False when there is nothing
    to hand on, or an answer file stays held."""
    several = len(documents) > 1
    try:
        with reviewlib.deciding():
            answer = _next_answer(request, request_path, several)
            groups = _revision_groups(request_path, request)
    except reviewlib.FileUnreadable:
        return False
    if answer is not None:
        verdict, covered, marker = answer
    if answer is None and not groups:
        return False
    if answer is not None:
        _print_answer(request, verdict, documents, root, vault, surface_root, covered if several else None)
    for group in groups:
        _print_revision(request, group, documents, root, vault, surface_root)
    sys.stdout.flush()
    if answer is not None and marker is not None:
        marker.write_bytes(b"")
    for group in groups:
        for path in group[4]:
            path.write_bytes(b"")
    if several:
        _print_open(request, request_path, documents)
    return True


def _print_sent_answers(request, request_path, documents, number, index, notes):
    """The answers block of a send: the answers changed since the previous send,
    after a first line `answers <id> send <n>: <K> changed of <M>`; none changed
    prints nothing. What was printed is recorded in the notes file."""
    page = _page_text(documents[index][1]) if 0 <= index < len(documents) else ""
    answers, changed = reviewlib.changed_answers(notes, page)
    if not changed:
        return
    print(f"answers {request['id']} send {number}: {len(changed)} changed of {len(answers)}")
    for answer_id, answer in changed:
        print(reviewlib.answer_line(answer_id, answer))
    try:
        reviewlib.mark_answers_sent(reviewlib.notes_path(request_path, index), changed)
    except reviewlib.NotesError:
        pass


def _hand_send(request, request_path, documents):
    """Print and mark handed on the earliest send no waiter has handed on:
    the `sent` line and one `note` line, with the note's last message, per
    open note of the send's document. False when there is no send, or its
    notes file is not yet whole."""
    try:
        with reviewlib.deciding():
            send = reviewlib.next_send(request_path)
    except reviewlib.FileUnreadable:
        return False
    if send is None:
        return False
    n, path, body = send
    notes, _ = _read_notes_to_print(request_path, body["index"])
    if notes is None:
        return False
    open_notes = reviewlib.notes_in_page_order([note for note in notes["notes"] if reviewlib.is_open_note(note)],
                                               _page_of(documents, body["index"]))
    name = body.get("file") if isinstance(body.get("file"), str) else (
        documents[body["index"]][0] if 0 <= body["index"] < len(documents) else "")
    print(f"sent {request['id']} {n}: {name}: {len(open_notes)} open notes")
    for note in open_notes:
        print(_note_line(note))
        print(_last_message(note))
    _print_sent_answers(request, request_path, documents, n, body["index"], notes)
    sys.stdout.flush()
    reviewlib.marker_of(path).write_bytes(b"")
    return True


def _is_news(name, request_id):
    """Whether a change of the file `name` of the review folder (None: names
    were lost) can change what the waiter of `request_id` prints."""
    if name is None:
        return True
    return ((name.startswith(f"{request_id}.") or name.endswith(".request.json"))
            and not name.endswith(QUIET_SUFFIXES))


def _wait_for_news(changes, request_id, until):
    """Sleep until a file of review `request_id` or a request changes, or until
    the monotonic time `until` (None: no time limit)."""
    while not changes.closed:
        left = None if until is None else until - time.monotonic()
        if left is not None and left <= 0:
            return
        if any(_is_news(name, request_id) for _, name in changes.wait(left)):
            time.sleep(SETTLE_SECONDS)
            return


def _revision_end(request, request_path):
    """The monotonic time at which the answered review ends by its age, or
    None."""
    left = reviewlib.seconds_until_aged(request_path, request)
    return None if left is None else time.monotonic() + left + AGE_MARGIN_SECONDS


def _wait(request, request_path, documents, timeout, root, vault, surface_root, surface):
    claim = reviewlib.seen_path(request_path)
    started = time.monotonic()
    deadline = None if timeout is None else started + timeout
    claimed = False
    hinted = False
    asleep = False
    reviewlib.set_owner(request_path, os.environ.get("CLAUDE_CODE_SESSION_ID") or "")
    with reviewlib.mark_waiting(request_path), contextlib.closing(dirwatch.FolderWatch()) as changes:
        changes.add(Path(request_path).parent)
        while deadline is None or time.monotonic() < deadline:
            if _hand_on(request, request_path, documents, root, vault, surface_root):
                return 0
            if _hand_send(request, request_path, documents):
                return 0
            closed = reviewlib.is_closed(request_path, request)
            if not Path(request_path).exists():
                print(f"withdrawn {request['id']}")
                return 1
            if closed:
                print(f"closed {request['id']}", flush=True)
                return 0
            claimed = claimed or claim.exists()
            if not claimed and not hinted and time.monotonic() - started >= ACK_SECONDS:
                hinted = True
                if not claim.exists() and Path(request_path).exists():
                    print(f"waiting: {surface.label} has not picked up review {request['id']} "
                          f"yet; {surface.unconfirmed_fix()}", flush=True)
            limits = [deadline, _revision_end(request, request_path),
                      None if claimed or hinted else started + ACK_SECONDS]
            if not asleep:
                asleep = True
                dirwatch.give_back_memory()
            _wait_for_news(changes, request["id"], min((at for at in limits if at is not None), default=None))
    print(f"timeout {request['id']}")
    return 1


def _rewait(request_id, timeout):
    """`compass review --wait <id>`: wait on an existing request for the next
    answer or revision no waiter has handed on yet."""
    try:
        vault = vaultlib.find_vault_root()
    except FileNotFoundError:
        sys.stderr.write("compass review: no .compass vault found\n")
        return 1
    found = reviewlib.find_request(vault, request_id)
    if found is None:
        sys.stderr.write(f"compass review: no review with id {request_id!r}\n")
        return 1
    request_path, request = found
    if reviewlib.is_read_only(request):
        sys.stderr.write(f"compass review: review {request_id!r} is a page to read; there is nothing to wait for\n")
        return 1
    located = reviewlib.locate(vault, request)
    if located is None:
        sys.stderr.write(f"compass review: cannot place the documents of review {request_id!r}\n")
        return 1
    surface, documents, surface_root = located
    try:
        root, _ = reviewlib.repo_of(documents[0][1])
    except reviewlib.GitUnavailable as exc:
        sys.stderr.write(f"compass review: {exc}\n")
        return 1
    several = len(documents) > 1
    if (_next_answer(request, request_path, several) is None and not _revision_groups(request_path, request)
            and reviewlib.is_closed(request_path, request)):
        if not Path(request_path).exists():
            print(f"withdrawn {request_id}")
            return 1
        if reviewlib.is_revisable(request) or reviewlib.closed_path(request_path).exists():
            print(f"closed {request_id}")
            return 0
        sys.stderr.write(f"compass review: every document of review {request_id!r} was already answered and handed on\n")
        return 1
    return _wait(request, request_path, documents, timeout, root, vault, surface_root, surface)


def _notes_command(request_id, action):
    """Run `action(request_path)` from `reviewlib` on the review `request_id`;
    exit 1 with a message on stderr when it cannot be carried out."""
    try:
        vault = vaultlib.find_vault_root()
    except FileNotFoundError:
        sys.stderr.write("compass review: no .compass vault found\n")
        return 1
    refused = reviewlib.notes_command(vault, request_id, action)
    if refused is None:
        return 0
    sys.stderr.write(f"compass review: {refused}\n")
    return 1


def _is_last_open_row(compass_vault, request):
    """Whether the human has answered no document of the pending `request`, sent
    no note round a waiter has not handed on, and only one document still waits:
    a newer review of that document leaves nothing for the request to wait on,
    so it is withdrawn instead of moved."""
    found = reviewlib.find_request(compass_vault, request.get("id"))
    if found is None:
        return False
    path, body = found
    return (len(reviewlib.waiting_indexes(path, body)) == 1 and not reviewlib.answered_indexes(path, body)
            and reviewlib.next_send(path) is None)


def _serve(opts):
    """`--serve`: run, start in the background, restart or stop the note service
    of the project."""
    try:
        vault = vaultlib.find_vault_root()
    except FileNotFoundError:
        sys.stderr.write("compass review: no .compass vault found\n")
        return 1
    import reviewserve
    import reviewmachine
    if opts["stop"]:
        if not opts["all"]:
            return reviewserve.stop_running(vault)
        running, why = reviewmachine.stop_all()
        if why:
            sys.stderr.write(f"compass review: {why}\n")
            return 1
        print("the review service stopped" if running else "no review service is running")
        return 0
    if opts["restart"]:
        if not reviewmachine.is_selected():
            sys.stderr.write(f"compass review: --restart replaces the machine's one service, which "
                             f"{reviewmachine.SWITCH}=rust selects\n")
            return 1
        why = reviewmachine.restart()
        if why:
            sys.stderr.write(f"compass review: the service did not restart: {why}\n")
            return 1
    if reviewmachine.is_selected():
        info = reviewmachine.start(vault)
        if info is None:
            sys.stderr.write("compass review: the service did not start\n")
            return 1
        reviewserve.announce(vault, info)
        return 0
    port = opts["port"] if opts["port"] is not None else reviewserve.default_port()
    if opts["detach"]:
        return reviewserve.run_detached(vault, port)
    return reviewserve.run_foreground(vault, port)


def _tour(request_id, steps_file):
    def action(request_path):
        try:
            steps = json.loads(Path(steps_file).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise reviewlib.NotesError(f"cannot read the steps from {steps_file}: {exc}")
        reviewlib.set_tour(request_path, steps)
    return _notes_command(request_id, action)


def _editor(name):
    """`--editor <name>`: make it the project's review editor and print what
    was done and the step left for the human."""
    try:
        vault = vaultlib.find_vault_root()
    except FileNotFoundError:
        print("no .compass vault found")
        return 1
    try:
        lines, step = reviewlib.set_editor(vault, name)
    except ValueError as exc:
        sys.stderr.write(f"compass review: {exc}\n")
        return 1
    except OSError as exc:
        sys.stderr.write(f"compass review: could not write plugin.yaml ({exc})\n")
        return 1
    for line in lines:
        print(line)
    if step:
        print(step)
    return 1 if any(line.startswith(f"{name.strip().lower()}: failed") for line in lines) else 0


def _same(a, b):
    return os.path.normcase(os.path.normpath(str(a))) == os.path.normcase(os.path.normpath(str(b)))


def _file_root(context):
    """The directory a request's `file` names are relative to: the `file_root`
    a surface's context gives, else its `root`."""
    return context.get("file_root") or context["root"]


def _prepare(given, read_only=False):
    """Check every file named on the command line, in order, and return
    `(documents, surface, context, vault, root, commit)`; raises
    `reviewlib.GitUnavailable` naming the first file that cannot go out.
    All files must sit in one vault and one git repository and be shown by
    one surface. Each editor is asked about its add-on once for all files. A
    page to read (`read_only`) goes only to the browser surface and raises
    `NotShown` for any other."""
    with reviewlib.shared_checks():
        return _check_documents(given, read_only)


class NeedsPage(reviewlib.GitUnavailable):
    """A Compass record sent to the browser without its page."""


class NotShown(reviewlib.GitUnavailable):
    """A page to read that the selected surface cannot show."""


def _check_documents(given, read_only=False):
    documents, first = [], None
    for name in given:
        document = Path(name).resolve()
        if not document.is_file():
            raise reviewlib.GitUnavailable(f"{name} is not a file")
        surface, context, reason = reviewlib.choose(document)
        if read_only and (reason or not reviewlib.shows_in_browser(surface)):
            raise NotShown(NOT_SHOWN)
        if reason:
            raise reviewlib.GitUnavailable(reason)
        try:
            vault = vaultlib.find_vault_root(document.parent, honor_env=False)
        except FileNotFoundError:
            raise reviewlib.GitUnavailable(f"{name} is outside a .compass vault")
        root, rel = reviewlib.repo_of(document, name)
        commit = reviewlib.committed_head(root, rel, name)
        if first is None:
            first = (surface, context, vault, root, commit)
        elif (surface is not first[0] or not _same(context["root"], first[1]["root"])
              or not _same(vault, first[2]) or not _same(root, first[3])):
            raise reviewlib.GitUnavailable(f"{name} is not in the same vault and repository as {given[0]}")
        documents.append(document)
    if reviewlib.shows_in_browser(first[0]):
        _require_pages(documents, given)
    return (documents, *first)


def _require_pages(documents, given):
    """Raise `NeedsPage` naming the first Markdown record of `documents` that
    has no `.html` page of the same folder and name among them. The browser
    shows a record alone as a title and the "You decide" box; with its page it
    shows the document."""
    pages = {_key(d) for d in documents if d.suffix.lower() == ".html"}
    for document, name in zip(documents, given):
        if document.suffix.lower() == ".md" and _key(document.with_suffix(".html")) not in pages:
            page = Path(name).with_suffix(".html")
            raise NeedsPage(f"{name} has no page for the browser: build {page} with `compass deck build <cards.json>`"
                            f" and send both files, `compass review {name} {page}`.")


def run(args):
    try:
        opts = _parse(list(args))
        given = []
        seen = set()
        for name in opts["files"]:
            if _key(name) not in seen:
                seen.add(_key(name))
                given.append(name)
        reasons = _reasons(opts["files"], opts["whys"])
        if reasons and len(given) < 2:
            raise ValueError("--why needs several files")
    except ValueError as exc:
        sys.stderr.write(f"compass review: {exc}\n{USAGE}")
        return 1
    if opts["serve"]:
        return _serve(opts)
    if opts["status"] and opts["all"]:
        return _status_all(opts["json"])
    if opts["status"]:
        return _status(opts["status_id"], opts["json"])
    if opts["cancel"] is not None:
        return _cancel(opts["cancel"])
    if opts["close"] is not None:
        return _close(opts["close"])
    if opts["rewait"] is not None:
        return _rewait(opts["rewait"], opts["timeout"])
    if opts["reply"] is not None:
        rid, note, text = opts["reply"]
        return _notes_command(rid, lambda path: reviewlib.reply(path, note, text))
    if opts["progress"] is not None:
        rid, state, text = opts["progress"]
        return _notes_command(rid, lambda path: reviewlib.set_progress(path, state, text, opts["step"], opts["of"]))
    if opts["tour"] is not None:
        return _tour(*opts["tour"])
    if opts["propose"] is not None:
        rid, note, card = opts["propose"]
        return _notes_command(rid, lambda path: reviewlib.propose_move(path, note, card))
    if opts["install"]:
        try:
            vault = vaultlib.find_vault_root()
        except FileNotFoundError:
            print("no .compass vault found")
            return 1
        for line in reviewlib.install(vault, automatic=opts["selected"]):
            print(line)
        return 0
    if opts["editor"] is not None:
        return _editor(opts["editor"])

    with reviewlib.resolved_once():
        return _send(opts, given, reasons)


def _send(opts, given, reasons):
    """Write the review request for the files `given`, hand it to its surface
    and, unless `--no-wait`, wait for the answer."""
    read_only = opts["read_only"]
    try:
        documents, surface, context, compass_vault, root, commit = _prepare(given, read_only)
    except NeedsPage as exc:
        print(exc)
        return 1
    except NotShown as exc:
        sys.stderr.write(f"not shown: {exc}\n")
        return 1
    except reviewlib.GitUnavailable as exc:
        print(f"not configured: {exc}")
        return 1

    # A newer request for a document replaces the pending one. A one-document
    # request is withdrawn, and its waiter reports it withdrawn; in a
    # several-document request only that document moves to the new review,
    # and the others stay open.
    carried = None if read_only else reviewlib.carried_notes(compass_vault, documents)
    for document in documents:
        while not read_only and (older := reviewlib.under_review(compass_vault, document)) is not None:
            if not _is_last_open_row(compass_vault, older) and reviewlib.move_out(compass_vault, older, document):
                continue
            if not reviewlib.cancel(compass_vault, older.get("id")):
                break
        for path, older in reviewlib.open_answered(compass_vault, document, read_only):
            if read_only or not reviewlib.holds_work_beside(path, older, documents):
                reviewlib.closed_path(path).write_bytes(b"")
    several = len(documents) > 1
    changes = b"" if read_only else reviewlib.changes_record(compass_vault, root, documents)
    request, request_path = reviewlib.write_request(
        compass_vault, surface.NAME, _file_root(context), documents[0], opts["title"],
        step_aside=not surface.has_focus(), commit=commit,
        documents=[(d, reasons.get(_key(g))) for d, g in zip(documents, given)] if several else None,
        session=os.environ.get("CLAUDE_CODE_SESSION_ID") or "",
        project=Path(compass_vault).parent.name, changes=changes, revisable=not read_only, carried=carried,
        read_only=read_only)
    if not read_only:
        reviewlib.set_owner(request_path, os.environ.get("CLAUDE_CODE_SESSION_ID") or "")
    surface.deliver(context, request_path)
    address = get_address(compass_vault, request["id"]) if read_only else ""
    print(f"requested {request['id']} {request['file']}{address}", flush=True)
    if read_only or not opts["wait"]:
        return 0
    rels = [entry["file"] for entry in request["files"]] if several else [request["file"]]
    # Files may move while the human reads, so the wait resolves them afresh.
    reviewlib.forget_resolved()
    return _wait(request, request_path, list(zip(rels, documents)), opts["timeout"], root, compass_vault,
                 _file_root(context), surface)
