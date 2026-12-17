"""Three methods that label an idea new or held, run on the labelled set.

  whole     one agent reads every document and labels the idea with a passage
  retrieve  a BM25 ranker gives the top k passages; the agent judges from those alone
  ranker    the ranker alone: the idea is held when its best passage scores at or above a cut-off

Documents are a dict of name to text; a passage is one blank-line separated
paragraph of a document. A model is injected as `ask(prompt)` returning
`{"text": <reply>, "tokens": <int>}`.
"""

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_DIR = REPO_ROOT / ".compass" / "tmp" / "idea-novelty"
METHODS = ("whole", "retrieve", "ranker")
BM25_K1 = 1.5
BM25_B = 0.75
ASK_TIMEOUT_SECONDS = 900
CHARS_PER_TOKEN = 4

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
    can do on this data.
    """
    scores = [
        (rank_passages(i["text"], documents, k=1) or [{"score": 0.0}])[0]["score"]
        for i in ideas
    ]
    best_cutoff, best_correct = 0.0, -1
    for cutoff in sorted(set(scores)):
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
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end < start:
        raise ValueError(f"reply holds no JSON object: {text[:80]!r}")
    data = json.loads(body[start : end + 1])
    label = str(data.get("label", "")).strip().lower()
    if label not in ("held", "new"):
        raise ValueError(f"reply label is neither held nor new: {data.get('label')!r}")
    passage = data.get("passage") if label == "held" else None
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


def run_method(method, ideas, documents, ask, *, k=5, cutoff=None):
    """Label every idea with one method; returns [{"id", "label", "passage", "tokens"}]."""
    if method not in METHODS:
        raise ValueError(
            f"unknown method {method!r}; known methods: {', '.join(METHODS)}"
        )
    if method == "ranker" and cutoff is None:
        raise ValueError("the ranker method needs a cut-off")
    rows = []
    for idea in ideas:
        if method == "ranker":
            answer, tokens = ranker_label(idea["text"], documents, cutoff), 0
        else:
            if method == "whole":
                prompt = whole_prompt(idea, documents)
            else:
                prompt = _retrieve_prompt(
                    idea, rank_passages(idea["text"], documents, k=k)
                )
            reply = ask(prompt)
            answer, tokens = parse_reply(reply["text"]), reply["tokens"]
        rows.append(
            {
                "id": idea["id"],
                "label": answer["label"],
                "passage": answer["passage"],
                "tokens": tokens,
            }
        )
    return rows


def _estimate_tokens(*texts):
    return sum(len(text) for text in texts) // CHARS_PER_TOKEN


def make_ask(family):
    """A model call for one family, reading the prompt from stdin.

    claude reports its own token usage; codex reports none, so its count is the
    prompt and reply length divided by four.
    """
    if family == "claude":
        command = ["claude", "-p", "--output-format", "json"]
    elif family == "codex":
        command = ["codex", "exec", "-s", "read-only", "-"]
    else:
        raise ValueError(
            f"unknown model family {family!r}; known families: claude, codex"
        )
    executable = shutil.which(command[0])
    if executable is None:
        raise RuntimeError(f"{command[0]} is not on PATH")
    command[0] = executable

    def ask(prompt):
        done = subprocess.run(
            command,
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=ASK_TIMEOUT_SECONDS,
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
    return {Path(p).stem: Path(p).read_text(encoding="utf-8") for p in paths}


def _main(argv=None):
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

    ideas = json.loads(Path(args.set).read_text(encoding="utf-8"))
    documents = read_documents(args.documents)
    cutoff = (
        args.cutoff if args.cutoff is not None else calibrate_cutoff(ideas, documents)
    )
    ask = make_ask(args.family)
    results, predictions = {}, {}
    for method in methods:
        predictions[method] = run_method(
            method, ideas, documents, ask, k=args.k, cutoff=cutoff
        )
        results[method] = score_method(ideas, predictions[method])
    out = Path(args.out)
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
