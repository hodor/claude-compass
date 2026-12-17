"""Three methods that call a note research or not, run twice each on the sample.

  claude   one Claude model calls each note
  second   a model of another family calls each note
  both     the two calls are used when they agree; a note they differ on is
           "unsure", which Compass hands to the human

A call is "research" (the note needs new evidence before anything is done),
"no research" (an idea to keep, or an instruction or correction to apply), or
"unsure". A model is injected as `ask(prompt)` returning the reply text.

  python run_methods.py [--dir DIR] [--second codex]

Reads DIR/sample.json and writes DIR/calls-<family>-run<n>.json per model run
and DIR/calls.json (method name to its two runs), all under the gitignored
`.compass/tmp/note-kind` folder.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile

from build_sample import DEFAULT_OUT, check_out_dir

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

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def parse_call(text):
    """The call in a reply, bare or inside a code fence."""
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
            raise ValueError(f"reply call is not research or no research: {call!r}")
    raise ValueError(f"reply holds no JSON object: {text[:80]!r}")


def run_model(notes, ask):
    """One run of one model: note id to its call."""
    return {note["id"]: parse_call(ask(PROMPT.format(text=note["text"]))) for note in notes}


def combine(first, second):
    """The call of the both method: the shared call, "unsure" where the two differ."""
    if set(first) != set(second):
        raise ValueError("the two runs do not call the same notes")
    return {n: first[n] if first[n] == second[n] else "unsure" for n in first}


def run_all(notes, ask_claude, ask_second, methods=METHODS):
    """Calls of the named methods, two runs each: {"claude": [...], "second": [...], "both": [...]}.

    Each model is run twice; run n of both pairs run n of claude with run n of
    the second family. A model no named method needs is not run.
    """
    unknown = [m for m in methods if m not in METHODS]
    if unknown:
        raise ValueError(f"unknown method {', '.join(unknown)}; known: {', '.join(METHODS)}")
    claude = second = None
    if "claude" in methods or "both" in methods:
        claude = [run_model(notes, ask_claude) for _ in range(RUNS)]
    if "second" in methods or "both" in methods:
        second = [run_model(notes, ask_second) for _ in range(RUNS)]
    results = {}
    if "claude" in methods:
        results["claude"] = claude
    if "second" in methods:
        results["second"] = second
    if "both" in methods:
        results["both"] = [combine(c, s) for c, s in zip(claude, second)]
    return results


def make_ask(family):
    """A model call for one family, reading the prompt from stdin.

    The call runs in an empty temporary folder outside the repository; claude
    is started with no tools.
    """
    if family == "claude":
        command = ["claude", "-p", "--output-format", "json", "--tools", ""]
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
    workdir = tempfile.TemporaryDirectory(prefix="note-kind-")

    def ask(prompt):
        done = subprocess.run(
            command,
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=ASK_TIMEOUT_SECONDS,
            cwd=workdir.name,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if done.returncode != 0:
            raise RuntimeError(f"{family} exited {done.returncode}: {done.stderr[:200]}")
        if family == "claude":
            data = json.loads(done.stdout)
            if not isinstance(data, dict):
                raise RuntimeError("claude printed JSON that is not an object")
            return data.get("result", "")
        return done.stdout

    return ask


def _main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", default=str(DEFAULT_OUT))
    parser.add_argument("--methods", default=",".join(METHODS))
    parser.add_argument(
        "--second", default="codex", help="family of the second model; not claude"
    )
    args = parser.parse_args(argv)
    if args.second == "claude":
        parser.error("--second must be a family other than claude")
    methods = [m.strip() for m in args.methods.split(",")]
    out = check_out_dir(args.dir)
    notes = json.loads((out / "sample.json").read_text(encoding="utf-8-sig"))
    for note in notes:
        if not isinstance(note, dict) or "id" not in note or "text" not in note:
            raise ValueError("sample.json holds a record without id and text")
    results = run_all(notes, make_ask("claude"), make_ask(args.second), methods)
    for method, runs in results.items():
        for n, calls in enumerate(runs, start=1):
            (out / f"calls-{method}-run{n}.json").write_text(
                json.dumps(calls, indent=2), encoding="utf-8"
            )
    (out / "calls.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"calls written to {out / 'calls.json'}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(_main())
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        sys.exit(f"error: {error}")
