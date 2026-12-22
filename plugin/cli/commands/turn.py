"""`compass turn` - what the Claude Code session that asked for a review does.

    compass turn --hook          the UserPromptSubmit, PreToolUse, PostToolUse,
                                 Stop and SessionEnd hook: records the turn
    compass turn --wake --hook   the background Stop hook (`asyncRewake`): waits
                                 on the session's open reviews and wakes it

Both read the hook's event on stdin and do nothing where the project has no
review folder. `--hook` records `running`, `ended` or `closed` for the session
(`reviewlib.write_turn`); at a prompt it also takes over the open reviews of a
session that is gone and tells Claude of each answer nobody has taken. The
hooks of a tool call, a stop and a session end start only for a session with an
`tmp/owners/<session>` mark in the vault (`reviewlib.mark_owner`), which a
session gets when it owns a review and loses once it owns no open one. A turn
that ends while a subagent, workflow or command of the session still runs in
the background, other than a `compass review --wait`, is recorded as running.

`--wake` marks itself as the waiter of every open review of the session that no
other command waits on. When the human answers one, it says so on stderr and
exits 2, which starts a turn in an idle session; the answer stays untaken until
that turn runs `compass review --wait <id>`. One answer wakes once. It exits 0
once it has nothing left to wait on. A failure never blocks the session.
"""

import contextlib
import json
import os
import sys

import dirwatch
import proctree
import reviewlib
import vaultlib

USAGE = "usage: compass turn [--wake] --hook"
WAKE_EXIT = 2
SESSION_CHECK_SECONDS = 30
_RECORDS = {"UserPromptSubmit": "running", "PreToolUse": "running", "PostToolUse": "running",
            "Stop": "ended", "SessionEnd": "closed"}


def records_usage(args):
    return False


def _build_take_line(path, request):
    review_id = path.name[: -len(".request.json")]
    title = reviewlib.read_review_title(request, review_id)
    return (f"Compass review {review_id} ({title}) holds an answer from the human that nobody has taken. "
            f"Run `compass review --wait {review_id}` in the background to take it.")


def _has_background_work(event):
    tasks = event.get("background_tasks")
    for task in tasks if isinstance(tasks, list) else []:
        if not isinstance(task, dict) or task.get("status") not in (None, "running", "pending"):
            continue
        command = str(task.get("command") or "")
        if task.get("type") == "monitor" or ("review" in command and "--wait" in command):
            continue
        return True
    return False


def _find_claude(directory, session, event_name):
    """The Claude Code process of the session: the one its turn record names
    while that runs, else the one found above this hook. A prompt looks again."""
    path = reviewlib.turn_path(directory, session)
    body = reviewlib.read_json(path) if path else None
    pid = body.get("pid") if isinstance(body, dict) else None
    if event_name != "UserPromptSubmit" and type(pid) is int and pid > 0 and proctree.is_running(pid):
        return pid
    return proctree.find_ancestor_pid("claude")


def _record(directory, session, event):
    name = event.get("hook_event_name")
    state = _RECORDS.get(name)
    if state is None:
        return 0
    last, stopped = "", False
    if name == "Stop":
        if _has_background_work(event):
            state, stopped = "running", True
        said = event.get("last_assistant_message")
        last = " ".join(said.split())[: reviewlib.LAST_WORDS_CHARS] if isinstance(said, str) else ""
    reviewlib.write_turn(directory, session, state, pid=_find_claude(directory, session, name), last=last,
                         prompted=name == "UserPromptSubmit", stopped=stopped)
    if name == "Stop" and state == "ended":
        reviewlib.settle(directory, session)
    if name == "UserPromptSubmit":
        reviewlib.adopt_orphans(directory, session)
        owned = reviewlib.list_reviews_of(directory, session)
        reviewlib.mark_owner(directory, session, bool(owned))
        lines = [_build_take_line(path, request) for path, request in owned
                 if not reviewlib.has_live_waiter(path) and any(reviewlib.count_pending_hand_on(path, request))]
        if lines:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": name, "additionalContext": "\n".join(lines)}}))
    if name in ("Stop", "SessionEnd") and not reviewlib.list_reviews_of(directory, session):
        reviewlib.mark_owner(directory, session, False)
    return 0


def _find_unwoken(path, request):
    """The mark of the answer on `path` that waits and has woken nobody, or None."""
    send, answers = reviewlib.count_pending_hand_on(path, request)
    if not send and not answers:
        return None
    mark = f"{send} {reviewlib.answer_count(path, request) if answers else 0}"
    try:
        woke = path.with_name(path.name.replace(".request.json", ".woke")).read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError):
        woke = ""
    return None if woke == mark else mark


def _wake(directory, session):
    me = os.getpid()
    claude = proctree.find_ancestor_pid("claude")
    mine = {}
    try:
        with contextlib.closing(dirwatch.FolderWatch()) as changes:
            changes.add(directory)
            while True:
                found = []
                for path, request in reviewlib.list_reviews_of(directory, session):
                    if reviewlib.has_live_waiter(path, but=me):
                        continue
                    if path not in mine:
                        mine[path] = reviewlib.waiter_path(path, me)
                        mine[path].write_bytes(b"")
                    mark = _find_unwoken(path, request)
                    if mark:
                        found.append((path, request, mark))
                if found:
                    for path, request, mark in found:
                        path.with_name(path.name.replace(".request.json", ".woke")).write_bytes(mark.encode("ascii"))
                    reviewlib.write_turn(directory, session, "woken")
                    sys.stderr.write("\n".join(_build_take_line(path, request) for path, request, _ in found) + "\n")
                    return WAKE_EXIT
                open_now = {path for path, _ in reviewlib.list_reviews_of(directory, session)
                            if not reviewlib.has_live_waiter(path, but=me)}
                for path in [path for path in mine if path not in open_now]:
                    mine.pop(path).unlink(missing_ok=True)
                if not mine or (claude and not proctree.is_running(claude)):
                    return 0
                changes.wait(SESSION_CHECK_SECONDS)
    finally:
        for waiter in mine.values():
            with contextlib.suppress(OSError):
                waiter.unlink()


def run(args, data=None):
    """`compass turn` with the words `args`; `data` is the event already read
    from stdin."""
    if "--hook" not in args:
        print(USAGE)
        return 0
    try:
        data = sys.stdin.buffer.read() if data is None else data
        event = json.loads(data.decode("utf-8", errors="replace"))
        session = event.get("session_id")
        start = os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd")
        directory = reviewlib.review_dir(vaultlib.find_vault_root(start))
        if not session or not directory.is_dir():
            return 0
        if "--wake" in args:
            return _wake(directory, session)
        return _record(directory, session, event)
    except Exception:
        return 0
