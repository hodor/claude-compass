"""Three methods that label an idea new or held, run on the labelled set.

  whole     one agent reads every document and labels the idea with a passage
  retrieve  a BM25 ranker gives the top k passages; the agent judges from those alone
  ranker    the ranker alone: the idea is held when its best passage scores at or above a cut-off

Documents are a dict of name to text; a passage is one blank-line separated
paragraph of a document. A model is injected as `ask(prompt)` returning
`{"text": <reply>, "tokens": <int>}`.
"""

import argparse
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from build_set import review_keys

sys.path.append(str(Path(__file__).resolve().parents[2] / "plugin" / "cli"))

import tmplib  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_DIR = REPO_ROOT / ".compass" / "tmp" / "idea-novelty"
METHODS = ("whole", "retrieve", "ranker")
BM25_K1 = 1.5
BM25_B = 0.75
ASK_TIMEOUT_SECONDS = 900
CHARS_PER_TOKEN = 4
RETRY_WAITS = (5, 20)

_WORD = re.compile(r"\w+")
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)

REPLY_FORMAT = (
    'Reply with JSON only: {"label": "held" or "new", "passage": "<document name and the decision, '
    'step or heading that says it>" or null}.'
)


def parse_methods(text):
    """Split a comma list into method names, refusing an empty list or unknown name."""
    names = [part.strip() for part in text.split(",")]
    if not text.strip(" ,") or any(not name for name in names):
        raise ValueError(f"no methods given; known methods: {', '.join(METHODS)}")
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise ValueError(f"method listed twice: {', '.join(repeated)}")
    unknown = [name for name in names if name not in METHODS]
    if unknown:
        raise ValueError(
            f"unknown method {', '.join(unknown)}; known methods: {', '.join(METHODS)}"
        )
    return names


def _tokens(text):
    return _WORD.findall(text.lower())


def _passages(documents):
    items = []
    for name, text in documents.items():
        for part in re.split(r"\n\s*\n", text):
            part = part.strip()
            if part:
                items.append((name, part))
    return items


def rank_passages(query, documents, k=5):
    """Top k passages of the documents by BM25 score against the query.

    Returns [{"document", "passage", "score"}], best first. Passages are the
    documents' own paragraphs, unchanged.
    """
    items = _passages(documents)
    if not items:
        return []
    counts = [Counter(_tokens(part)) for _, part in items]
    lengths = [sum(c.values()) for c in counts]
    average = (sum(lengths) / len(items)) or 1.0
    frequency = Counter(term for c in counts for term in c)
    total = len(items)
    query_terms = set(_tokens(query))
    scored = []
    for (name, part), count, length in zip(items, counts, lengths):
        score = 0.0
        for term in query_terms:
            tf = count.get(term, 0)
            if not tf:
                continue
            idf = math.log(
                1 + (total - frequency[term] + 0.5) / (frequency[term] + 0.5)
            )
            score += (
                idf
                * tf
                * (BM25_K1 + 1)
                / (tf + BM25_K1 * (1 - BM25_B + BM25_B * length / average))
            )
        scored.append({"document": name, "passage": part, "score": score})
    scored.sort(key=lambda item: -item["score"])
    return scored[:k]


def ranker_label(query, documents, cutoff):
    """Held when the best passage scores at or above the cut-off, new below it."""
    top = rank_passages(query, documents, k=1)
    if top and top[0]["score"] >= cutoff:
        return {"label": "held", "passage": top[0]["passage"]}
    return {"label": "new", "passage": None}


def calibrate_cutoff(ideas, documents):
    """The cut-off giving the ranker its best accuracy on the set.

    Fitted on the labelled set itself, so the ranker baseline is the best it
    can do on this data. Each observed score is a candidate, and so is one
    above them all, which labels every idea new.
    """
    scores = [
        (rank_passages(i["text"], documents, k=1) or [{"score": 0.0}])[0]["score"]
        for i in ideas
    ]
    best_cutoff, best_correct = 0.0, -1
    for cutoff in sorted(set(scores)) + [max(scores, default=0.0) + 1.0]:
        correct = sum(
            1 for s, i in zip(scores, ideas) if (s >= cutoff) == (i["label"] == "held")
        )
        if correct > best_correct:
            best_cutoff, best_correct = cutoff, correct
    return best_cutoff


def parse_reply(text):
    """Read {"label", "passage"} from a reply, bare or inside a code fence."""
    fenced = _FENCE.search(text)
    body = fenced.group(1) if fenced else text
    decoder = json.JSONDecoder()
    data = None
    for match in re.finditer(r"\{", body):
        try:
            data, _ = decoder.raw_decode(body, match.start())
            break
        except ValueError:
            continue
    if data is None:
        raise ValueError(f"reply holds no JSON object: {text[:80]!r}")
    label = str(data.get("label", "")).strip().lower()
    if label not in ("held", "new"):
        raise ValueError(f"reply label is neither held nor new: {data.get('label')!r}")
    passage = data.get("passage") if label == "held" else None
    if isinstance(passage, (list, tuple)):
        passage = "; ".join(str(part) for part in passage)
    elif passage is not None and not isinstance(passage, str):
        passage = str(passage)
    return {"label": label, "passage": passage or None}


def whole_prompt(idea, documents):
    parts = [
        "Decide whether the documents below already say the idea. Answer held if a passage "
        "states it, new if none does.",
        REPLY_FORMAT,
    ]
    parts.extend(f"=== {name} ===\n{text}" for name, text in documents.items())
    parts.append(f"IDEA:\n{idea['text']}")
    return "\n\n".join(parts)


def _retrieve_prompt(idea, shown):
    parts = [
        "Decide whether the passages below already say the idea. Answer held if a passage "
        "states it, new if none does.",
        REPLY_FORMAT,
    ]
    parts.extend(f"=== {item['document']} ===\n{item['passage']}" for item in shown)
    parts.append(f"IDEA:\n{idea['text']}")
    return "\n\n".join(parts)


class MethodFailed(ValueError):
    """A method stopped on one idea; `rows` holds the ideas labelled before it."""

    def __init__(self, message, rows):
        super().__init__(message)
        self.rows = rows


def _ask_with_retries(ask, prompt, waits, sleep):
    """One parsed reply; a failed call or reply is retried after each wait in turn."""
    for attempt in range(len(waits) + 1):
        try:
            reply = ask(prompt)
            return parse_reply(reply["text"]), reply["tokens"]
        except (ValueError, RuntimeError, subprocess.TimeoutExpired):
            if attempt == len(waits):
                raise
            sleep(waits[attempt])


def run_method(
    method,
    ideas,
    documents,
    ask,
    *,
    k=5,
    cutoff=None,
    done=None,
    on_row=None,
    sleep=time.sleep,
    waits=(),
):
    """Label every idea with one method; returns [{"id", "label", "passage", "tokens"}].

    `done` maps idea id to a row already labelled; those ideas are not asked
    again. `on_row` receives each newly labelled row as soon as it is parsed.
    A failed model call is retried after each wait in `waits`, none by default;
    when the last retry fails the method stops with MethodFailed holding the rows labelled so far.
    """
    if method not in METHODS:
        raise ValueError(
            f"unknown method {method!r}; known methods: {', '.join(METHODS)}"
        )
    if method == "ranker" and cutoff is None:
        raise ValueError("the ranker method needs a cut-off")
    if method == "retrieve" and k < 1:
        raise ValueError(f"retrieve needs at least one passage per idea, got k={k}")
    done = done or {}
    rows = []
    for idea in ideas:
        if idea["id"] in done:
            rows.append(done[idea["id"]])
            continue
        if method == "ranker":
            answer, tokens = ranker_label(idea["text"], documents, cutoff), 0
        else:
            if method == "whole":
                prompt = whole_prompt(idea, documents)
            else:
                prompt = _retrieve_prompt(
                    idea, rank_passages(idea["text"], documents, k=k)
                )
            try:
                answer, tokens = _ask_with_retries(ask, prompt, waits, sleep)
            except (ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
                raise MethodFailed(
                    f"{method}, idea {idea['id']}: {error}", rows
                ) from error
        row = {
            "id": idea["id"],
            "label": answer["label"],
            "passage": answer["passage"],
            "tokens": tokens,
        }
        if on_row is not None:
            on_row(row)
        rows.append(row)
    return rows


def hash_set_file(path):
    """SHA-256 of the set file's bytes, as hex."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _read_lines(path):
    text = Path(path).read_bytes().decode("utf-8", errors="replace")
    return [line.lstrip("\ufeff") for line in text.splitlines()]


def _is_row(data):
    return (
        isinstance(data, dict)
        and isinstance(data.get("id"), str)
        and data.get("label") in ("held", "new")
    )


def read_rows_file(path):
    """(header, rows) of a rows file; a line that is not JSON is skipped."""
    header, rows = None, []
    for line in _read_lines(path):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and "set_hash" in data:
            header = header or data
        elif _is_row(data):
            rows.append(data)
    return header, rows


def read_partial_file(path):
    """Rows of a partial-<family>-<method>.json file, a JSON list of rows."""
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, list):
        raise ValueError(f"{path} is not a JSON list of rows")
    return [row for row in data if _is_row(row)]


class RowLog:
    """Appends labelled rows to a rows file, one flushed JSON line each."""

    def __init__(self, path, header):
        self.path = Path(path)
        self.header = header

    def append(self, row):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        prefix = ""
        if self.path.exists() and self.path.stat().st_size:
            with self.path.open("rb") as handle:
                handle.seek(-1, 2)
                if handle.read(1) not in (b"\n", b"\r"):
                    prefix = "\n"
        lines = [json.dumps(row)]
        if self.header is not None:
            lines.insert(0, json.dumps(self.header))
            self.header = None
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(prefix + "\n".join(lines) + "\n")
            handle.flush()


def open_method_rows(out, family, method, ideas, set_hash, k):
    """Saved rows for one method as ({id: row}, RowLog), refusing rows of another run.

    Rows come from `rows-<family>-<method>.jsonl` and from an old-format
    `partial-<family>-<method>.json`; the first row of an idea wins. Old-format
    rows are copied into the rows file so it holds every saved row.
    """
    out = Path(out)
    path = out / f"rows-{family}-{method}.jsonl"
    partial = out / f"partial-{family}-{method}.json"
    header = {"set_hash": set_hash, "family": family, "method": method}
    if method == "retrieve":
        header["k"] = k
    saved_header, saved = (None, [])
    if path.exists():
        saved_header, saved = read_rows_file(path)
    if saved_header is not None:
        if saved_header.get("set_hash") != set_hash:
            raise ValueError(
                f"{path} holds rows made from a different set file; "
                "use another --out or move that file aside"
            )
        if method == "retrieve" and saved_header.get("k") != k:
            raise ValueError(
                f"{path} holds rows made with k={saved_header.get('k')}, "
                f"this run uses k={k}; use another --out or move that file aside"
            )
    old = read_partial_file(partial) if partial.exists() else []
    known = {idea["id"] for idea in ideas}
    stray = sorted({row["id"] for row in saved + old} - known)
    if stray:
        raise ValueError(
            f"{method} rows hold ideas that are not in the set: {', '.join(stray)}"
        )
    done = {}
    for row in saved:
        done.setdefault(row["id"], row)
    log = RowLog(path, None if saved_header is not None or saved else header)
    for row in old:
        if row["id"] not in done:
            done[row["id"]] = row
            log.append(row)
    return done, log


def _estimate_tokens(*texts):
    return sum(len(text) for text in texts) // CHARS_PER_TOKEN


def make_ask(family):
    """A model call for one family, reading the prompt from stdin.

    The call runs in an empty temporary folder outside the repository, and
    claude is started with no tools, so the answer key is not within its reach.
    claude reports its own token usage; codex reports none, so its count is the
    prompt and reply length divided by four.
    """
    if family == "claude":
        command = ["claude", "-p", "--output-format", "json", "--tools", ""]
    elif family == "codex":
        command = [
            "codex", "exec", "-s", "read-only", "--skip-git-repo-check",
            "--ephemeral", "-",
        ]
    else:
        raise ValueError(
            f"unknown model family {family!r}; known families: claude, codex"
        )
    executable = shutil.which(command[0])
    if executable is None:
        raise RuntimeError(f"{command[0]} is not on PATH")
    command[0] = executable

    def ask(prompt):
        with tmplib.scratch_folder("idea-novelty-") as workdir:
            done = subprocess.run(
                command,
                input=prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=ASK_TIMEOUT_SECONDS,
                cwd=workdir,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if done.returncode != 0:
                raise RuntimeError(
                    f"{family} exited {done.returncode}: {done.stderr[:200]}"
                )
            if family == "claude":
                data = json.loads(done.stdout)
                usage = data.get("usage", {})
                tokens = sum(
                    usage.get(key, 0)
                    for key in (
                        "input_tokens",
                        "cache_creation_input_tokens",
                        "cache_read_input_tokens",
                        "output_tokens",
                    )
                )
                return {"text": data.get("result", ""), "tokens": tokens}
            return {"text": done.stdout, "tokens": _estimate_tokens(prompt, done.stdout)}

    return ask


def read_documents(paths):
    """Document texts keyed by file stem, widened by folder names where stems clash."""
    paths = [Path(p) for p in paths]
    return {
        key: path.read_text(encoding="utf-8-sig")
        for path, key in zip(paths, review_keys(paths))
    }


def _main(argv=None, *, sleep=time.sleep):
    from score import results_table, score_method, verdict_sentence

    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--methods", default="whole,retrieve,ranker")
    parser.add_argument("--set", default=str(TMP_DIR / "final.json"))
    parser.add_argument(
        "--documents", nargs="+", help="spec, parent spec, plan and skill texts"
    )
    parser.add_argument("--family", default="claude", help="claude or codex")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument(
        "--cutoff", type=float, help="ranker cut-off; fitted on the set when absent"
    )
    parser.add_argument("--out", default=str(TMP_DIR))
    args = parser.parse_args(argv)
    try:
        methods = parse_methods(args.methods)
    except ValueError as error:
        parser.error(str(error))
    if not args.documents:
        parser.error("--documents is required")
    if args.k < 1:
        parser.error("--k must be at least 1")

    ideas = json.loads(Path(args.set).read_text(encoding="utf-8-sig"))
    set_hash = hash_set_file(args.set)
    documents = read_documents(args.documents)
    cutoff = (
        args.cutoff if args.cutoff is not None else calibrate_cutoff(ideas, documents)
    )
    out = Path(args.out)
    saved = {
        method: open_method_rows(out, args.family, method, ideas, set_hash, args.k)
        for method in methods
        if method != "ranker"
    }
    needs_model = any(
        idea["id"] not in done for done, _ in saved.values() for idea in ideas
    )
    ask = make_ask(args.family) if needs_model else None
    results, predictions = {}, {}
    for method in methods:
        done, log = saved.get(method, ({}, None))
        try:
            predictions[method] = run_method(
                method, ideas, documents, ask, k=args.k, cutoff=cutoff,
                done=done, on_row=log.append if log else None, sleep=sleep,
                waits=RETRY_WAITS,
            )
        except MethodFailed as failure:
            raise MethodFailed(
                f"{failure}; {len(failure.rows)} labelled ideas are saved in {log.path}; "
                "run again with the same --out to resume",
                failure.rows,
            ) from failure
        results[method] = score_method(
            ideas, predictions[method], documents
        )
        out.mkdir(parents=True, exist_ok=True)
        (out / f"scored-{args.family}-{method}.json").write_text(
            json.dumps(results[method], indent=2), encoding="utf-8"
        )
    out.mkdir(parents=True, exist_ok=True)
    (out / f"predictions-{args.family}.json").write_text(
        json.dumps(predictions, indent=2), encoding="utf-8"
    )
    (out / f"results-{args.family}.json").write_text(
        json.dumps(results, indent=2), encoding="utf-8"
    )
    print(results_table(results))
    print()
    print(verdict_sentence(results))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(_main())
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        sys.exit(f"error: {error}")
