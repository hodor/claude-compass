"""Three methods that call a note research or not, run twice each on the sample.

  claude   one Claude model calls each note
  second   a model of another family calls each note
  both     the two calls are used when they agree; a note they differ on is
           "unsure", which Compass hands to the human

A call is "research" (the note needs new evidence before anything is done),
"no research" (an idea to keep, or an instruction or correction to apply), or
"unsure". A model is injected as `ask(prompt)` returning the reply text.

  python run_methods.py [--dir DIR] [--methods claude,second,both] [--second codex]
                        [--contexts FILE]

With a contexts file (see build_contexts.py) each prompt also carries what the
note answered: the question Compass had asked, the document and the passage,
the same things the human saw on the card. What happened next is never given.

Reads DIR/sample.json and writes DIR/calls-<method>-run<n>.json per run and
DIR/calls.json (method name to its two runs), all under the gitignored
`.compass/tmp/note-kind` folder. Each model call is appended to
DIR/saved-<family>.jsonl as it finishes, keyed by run, note id and a hash of
the note text and its context; a rerun asks a model only for the calls not
saved there.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from build_sample import DEFAULT_OUT, check_out_dir

sys.path.append(str(Path(__file__).resolve().parents[2] / "plugin" / "cli"))

import tmplib  # noqa: E402

RUNS = 2
ASK_TIMEOUT_SECONDS = 900
METHODS = ("claude", "second", "both")

PROMPT = """You read one note a person wrote while reviewing a document. Decide whether acting on it needs new evidence first.

research: the note asks to find out, check, compare or investigate something that is not known yet, so work must produce new evidence before anything is changed.
no research: everything else. That is an idea the person wants kept as they wrote it, an instruction to change something, or a correction of a mistake.

Reply with JSON only: {{"call": "research"}} or {{"call": "no research"}}.

NOTE:
{text}
"""

CONTEXT_INTRO = (
    "The note was a reply to something. Here is what it replied to, so you can read it as the person meant it.\n\n"
)
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def parse_call(text):
    """The call in a reply, bare or inside a code fence."""
    if not isinstance(text, str):
        raise ValueError("reply is not text")
    fenced = _FENCE.search(text)
    body = fenced.group(1) if fenced else text
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", body):
        try:
            data, _ = decoder.raw_decode(body, match.start())
        except ValueError:
            continue
        if isinstance(data, dict):
            call = str(data.get("call", "")).strip().lower()
            if call in ("research", "no research"):
                return call
            raise ValueError("reply call is not research or no research")
    raise ValueError("reply holds no JSON object")


def context_parts(context):
    """The (asked, document, passage) texts of a context record, each empty when unknown."""
    if not isinstance(context, dict):
        return "", "", ""
    confidence = context.get("confidence")
    confidence = confidence if isinstance(confidence, dict) else {}

    def known(field, level=None):
        value = context.get(field)
        if confidence.get(level or field) == "not found" or not isinstance(value, str):
            return ""
        return value.strip()

    title, about = known("about_title", "about"), known("about")
    document = ": ".join(part for part in (title, about) if part)
    return known("asked"), document, known("passage")


def build_prompt(note, context=None):
    """The prompt for one note, with the context it answered when there is any."""
    parts = context_parts(context)
    if not any(parts):
        return PROMPT.format(text=note["text"])
    head = PROMPT.split("NOTE:")[0].format()
    labelled = zip(("COMPASS HAD ASKED:", "THE DOCUMENT:", "THE PASSAGE THE NOTE WAS ATTACHED TO:"), parts)
    section = "".join(f"{label}\n{text}\n\n" for label, text in labelled if text)
    return f"{head}{CONTEXT_INTRO}{section}NOTE:\n{note['text']}\n"


def text_hash(text, context=None):
    """A short fingerprint of a note's text and the context shown with it."""
    raw = text.encode("utf-8", errors="surrogatepass")
    parts = context_parts(context)
    if any(parts):
        raw += b"\0" + json.dumps(parts).encode("utf-8", errors="surrogatepass")
    return hashlib.sha256(raw).hexdigest()[:16]


class CallLog:
    """The calls of one model family, appended to a JSON-lines file as each finishes.

    A call is found again by run number, note id and the hash of the note text
    and its context, so a note whose text or context changed is asked again. A line cut short by a crash is
    ignored.
    """

    def __init__(self, path):
        self.path = path
        self.calls = {}
        self._needs_newline = False
        if path.exists():
            raw = path.read_bytes()
            self._needs_newline = bool(raw) and not raw.endswith(b"\n")
            for line in raw.decode("utf-8", errors="replace").splitlines():
                try:
                    row = json.loads(line)
                    key = (row["run"], row["id"], row["hash"])
                    call = row["call"]
                except (ValueError, KeyError, TypeError):
                    continue
                if call in ("research", "no research"):
                    self.calls[key] = call

    def get(self, run, note, context=None):
        return self.calls.get((run, note["id"], text_hash(note["text"], context)))

    def put(self, run, note, call, context=None):
        key = (run, note["id"], text_hash(note["text"], context))
        line = json.dumps({"run": key[0], "id": key[1], "hash": key[2], "call": call})
        with open(self.path, "a", encoding="utf-8") as handle:
            if self._needs_newline:
                handle.write("\n")
                self._needs_newline = False
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        self.calls[key] = call


def check_notes(notes):
    """Refuse a sample whose notes the runs could not tell apart."""
    if not isinstance(notes, list) or not notes:
        raise ValueError("sample.json holds no notes")
    seen = set()
    for note in notes:
        if (
            not isinstance(note, dict)
            or not isinstance(note.get("id"), str)
            or not isinstance(note.get("text"), str)
        ):
            raise ValueError("sample.json holds a record without a string id and text")
        if note["id"] in seen:
            raise ValueError(f"sample.json repeats note id {note['id']}")
        seen.add(note["id"])


def check_methods(methods):
    """Refuse a method name that is not one of METHODS."""
    unknown = [m for m in methods if m not in METHODS]
    if unknown:
        raise ValueError(
            f"unknown method {', '.join(repr(m) for m in unknown)}; known: {', '.join(METHODS)}"
        )


def run_model(notes, ask, log=None, run=0, contexts=None):
    """One run of one model: note id to its call.

    contexts maps note id to the record of what the note answered. With a log, a
    call already saved for the run, id, text and context is reused and each new
    call is saved as soon as it is parsed.
    """
    contexts = contexts or {}
    calls = {}
    for note in notes:
        context = contexts.get(note["id"])
        call = log.get(run, note, context) if log else None
        if call is None:
            try:
                call = parse_call(ask(build_prompt(note, context)))
            except ValueError as error:
                raise ValueError(f"note {note['id']}: {error}") from None
            if log:
                log.put(run, note, call, context)
        calls[note["id"]] = call
    return calls


def combine(first, second):
    """The call of the both method: the shared call, "unsure" where the two differ."""
    if set(first) != set(second):
        raise ValueError("the two runs do not call the same notes")
    return {n: first[n] if first[n] == second[n] else "unsure" for n in first}


def run_all(notes, ask_claude, ask_second, methods=METHODS, logs=None, contexts=None):
    """Calls of the named methods, two runs each: {"claude": [...], "second": [...], "both": [...]}.

    Each model is run twice; run n of both pairs run n of claude with run n of
    the second family. A model no named method needs is not run. logs maps
    "claude" and "second" to a CallLog that saves and resumes that model's calls;
    contexts maps note id to the record of what the note answered.
    """
    check_methods(methods)
    logs = logs or {}
    claude = second = None
    if "claude" in methods or "both" in methods:
        claude = [
            run_model(notes, ask_claude, logs.get("claude"), run, contexts)
            for run in range(1, RUNS + 1)
        ]
    if "second" in methods or "both" in methods:
        second = [
            run_model(notes, ask_second, logs.get("second"), run, contexts)
            for run in range(1, RUNS + 1)
        ]
    results = {}
    if "claude" in methods:
        results["claude"] = claude
    if "second" in methods:
        results["second"] = second
    if "both" in methods:
        results["both"] = [combine(c, s) for c, s in zip(claude, second)]
    return results


def _read_back(handle):
    handle.seek(0)
    return handle.read().decode("utf-8", errors="replace")


def make_ask(family):
    """A model call for one family, reading the prompt from stdin.

    The call runs in an empty temporary folder outside the repository, keeps no
    session on disk, and claude is started with no tools. Output goes to
    temporary files, so a timeout returns when the model tool is killed even if
    a process it started still holds its output open.
    """
    if family == "claude":
        command = [
            "claude", "-p", "--output-format", "json", "--tools", "",
            "--no-session-persistence",
        ]
    elif family == "codex":
        command = [
            "codex", "exec", "-s", "read-only", "--skip-git-repo-check",
            "--ephemeral", "-",
        ]
    else:
        raise ValueError(f"unknown model family {family!r}; known: claude, codex")
    executable = shutil.which(command[0])
    if executable is None:
        raise RuntimeError(f"{command[0]} is not on PATH")
    command[0] = executable

    def ask(prompt):
        with tmplib.scratch_folder("note-kind-") as workdir:
            with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
                done = subprocess.run(
                    command,
                    input=prompt,
                    text=True,
                    encoding="utf-8",
                    stdout=out,
                    stderr=err,
                    timeout=ASK_TIMEOUT_SECONDS,
                    cwd=workdir,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                stdout = done.stdout if done.stdout is not None else _read_back(out)
                stderr = done.stderr if done.stderr is not None else _read_back(err)
            if done.returncode != 0:
                raise RuntimeError(f"{family} exited {done.returncode}: {stderr[:200]}")
            if family == "claude":
                try:
                    data = json.loads(stdout)
                except ValueError:
                    raise RuntimeError("claude printed output that is not JSON") from None
                if not isinstance(data, dict):
                    raise RuntimeError("claude printed JSON that is not an object")
                if data.get("is_error"):
                    raise RuntimeError("claude reported an error")
                result = data.get("result")
                if not isinstance(result, str):
                    raise RuntimeError("claude reply holds no result text")
                return result
            return stdout

    return ask


def _main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", default=str(DEFAULT_OUT))
    parser.add_argument("--methods", default=",".join(METHODS))
    parser.add_argument(
        "--second", default="codex", help="family of the second model; not claude"
    )
    parser.add_argument("--contexts", help="JSON of note id to what the note answered")
    args = parser.parse_args(argv)
    if args.second == "claude":
        parser.error("--second must be a family other than claude")
    methods = [m.strip() for m in args.methods.split(",")]
    check_methods(methods)
    out = check_out_dir(args.dir)
    notes = json.loads((out / "sample.json").read_text(encoding="utf-8-sig"))
    check_notes(notes)
    contexts = None
    if args.contexts:
        contexts = json.loads(Path(args.contexts).read_text(encoding="utf-8-sig"))
        if not isinstance(contexts, dict):
            raise ValueError("contexts must be a JSON object of note id to context")
    needs_claude = "claude" in methods or "both" in methods
    needs_second = "second" in methods or "both" in methods
    logs = {}
    if needs_claude:
        logs["claude"] = CallLog(out / "saved-claude.jsonl")
    if needs_second:
        logs["second"] = CallLog(out / f"saved-{args.second}.jsonl")
    results = run_all(
        notes,
        make_ask("claude") if needs_claude else None,
        make_ask(args.second) if needs_second else None,
        methods,
        logs,
        contexts,
    )
    for method, runs in results.items():
        for n, calls in enumerate(runs, start=1):
            (out / f"calls-{method}-run{n}.json").write_text(
                json.dumps(calls, indent=2), encoding="utf-8"
            )
    (out / "calls.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"calls written to {out / 'calls.json'}")
    print(f"prompts carry context: {'yes' if contexts is not None else 'no'}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(_main())
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        sys.exit(f"error: {error}")
