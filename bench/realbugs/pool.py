"""The real-bug pool: which bugs Compass's checks are measured on.

`pool.py` selects subjects from local snapshots of SWE-bench-Live's Python
split and SWE-bench Verified, keeps only subjects that carry a fixing test,
checks each subject against a per-model training-cutoff table, and writes a
pool manifest, one JSON line per kept subject, with the fields grading needs:
issue id, repository, pre-fix commit, fix patch, test patch, problem
statement, source collection and the cutoff verdict for the model the run
names.

    python bench/realbugs/pool.py build --snapshot DIR [--verified DIR] \\
        [--model MODEL] --out FILE

A snapshot is a directory of JSONL files, one SWE-bench-shaped subject per
line: `instance_id`, `repo`, `base_commit`, `patch`, `test_patch`,
`problem_statement` and `created_at` (ISO 8601 UTC). Rows read from
`--snapshot` are the Live collection; rows read from `--verified` are the
Verified collection and must each carry `collection: "verified"` in the
snapshot, or the build fails, so a report can always refuse to show Verified
without Live beside it.

The cutoff table below is data: each entry names a model's cutoff date and
the page it was read from. The verdict is recomputed for the model each run
names, never assumed once for all models; a model the table lacks fails the
build instead of guessing a cutoff. A subject whose issue predates the named
model's cutoff stays in the manifest marked `cutoff: excluded` with its
reason, so the exclusion is recorded and never silent. A subject with no
fixing test (a missing, empty or whitespace `test_patch`) is dropped and gets
no row at all.
"""

import argparse
import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

CUTOFFS_READ = "2026-12-05"

ANTHROPIC_CUTOFFS_URL = (
    "https://support.claude.com/en/articles/8114494-"
    "how-up-to-date-is-claude-s-training-data")
BEDROCK_SONNET_45_URL = (
    "https://docs.aws.amazon.com/bedrock/latest/userguide/"
    "model-card-anthropic-claude-sonnet-4-5.html")
OPENAI_ASTRA_URL = "https://developers.openai.com/api/docs/models/gpt-6-astra"
BENCHGECKO_HORIZON_URL = "https://benchgecko.ai/gecko-tests/knowledge-horizon"

# The per-model training-cutoff table, each entry naming the cutoff date and
# the page it was read from on CUTOFFS_READ. Vendor dates given only to a
# month are stored as that month's last day, so a subject dated inside the
# named month is conservatively excluded. `deepseek-flash` has no vendor
# cutoff, so its row carries the measured knowledge horizon BenchGecko
# published for DeepSeek V4.1 Flash, the model this project's pricelib
# resolves `deepseek-flash` to, and the note says the date is measured.
CUTOFFS = {
    "claude-sonnet-4-5": {
        "cutoff": "2025-04-30",
        "source": BEDROCK_SONNET_45_URL,
        "note": "the card reads Apr 2025",
    },
    "claude-haiku-5-5": {
        "cutoff": "2026-06-30",
        "source": ANTHROPIC_CUTOFFS_URL,
    },
    "claude-sonnet-5-5": {
        "cutoff": "2026-06-30",
        "source": ANTHROPIC_CUTOFFS_URL,
    },
    "claude-opus-5-5": {
        "cutoff": "2026-06-30",
        "source": ANTHROPIC_CUTOFFS_URL,
    },
    "gpt-6-astra": {
        "cutoff": "2026-04-30",
        "source": OPENAI_ASTRA_URL,
    },
    "deepseek-flash": {
        "cutoff": "2026-05-31",
        "source": BENCHGECKO_HORIZON_URL,
        "note": "measured knowledge horizon; DeepSeek publishes no training cutoff",
    },
}

# The model a run measures when it names none: the measured checker's shipped
# model in this harness. The measured checker is the validator; Compass's
# model table resolves the validator's strong tier to opus, and the shipped
# opus model id is the one below.
DEFAULT_MODEL = "claude-opus-5-5"

# Every subject must carry these fields; `test_patch` is the filter and
# `created_at` feeds the cutoff verdict, so each has its own handling.
REQUIRED_FIELDS = ("instance_id", "repo", "base_commit", "patch", "problem_statement")


class PoolError(Exception):
    """The pool build failed; the message says why."""


def _parse_created(text):
    """The UTC date a subject's issue was created, or None when unreadable.

    A timestamp is judged at its UTC instant, never by its wall-clock date,
    so a positive offset that crosses the cutoff day cannot sneak a
    pre-cutoff issue past the check. A timestamp with no offset is read as
    UTC, the snapshot contract.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    normalized = text.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).date()


def _verdict(row, model, cutoff, entry):
    """`(verdict, reason)` for one kept subject against one model's cutoff."""
    created = _parse_created(row.get("created_at"))
    if created is None:
        reason = (
            f"created_at {row.get('created_at')!r} is not a readable date, so "
            f"the post-cutoff check against the {model} training cutoff "
            f"{cutoff} cannot run"
        )
        return "excluded", reason
    if created <= cutoff:
        reason = (
            f"issue created {created.isoformat()} is on or before the {model} "
            f"training cutoff {cutoff} ({entry['source']})"
        )
        return "excluded", reason
    return "included", None


def _read_snapshot(snapshot, collection):
    """Every subject of one snapshot, as (row, source file) pairs.

    `collection` is the manifest value the rows of this source carry. A
    Verified row must carry `collection: "verified"` in the snapshot itself;
    a row without the marker fails the build.
    """
    directory = Path(os.path.abspath(snapshot))
    if not directory.is_dir():
        raise PoolError(f"snapshot {directory} is not a directory")
    files = sorted(directory.glob("*.jsonl"))
    if not files:
        raise PoolError(f"snapshot {directory} holds no .jsonl files")
    rows = []
    for path in files:
        try:
            rows.extend(_read_file(path, collection))
        except UnicodeDecodeError as error:
            raise PoolError(f"{path}: not UTF-8: {error}")
    return rows


def _read_file(path, collection):
    """The subjects of one snapshot file, as (row, source file) pairs."""
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise PoolError(f"{path}:{line_number}: unreadable JSON: {error}")
            if not isinstance(row, dict):
                raise PoolError(f"{path}:{line_number}: row is not a JSON object")
            for field in REQUIRED_FIELDS:
                if field not in row:
                    raise PoolError(f"{path}:{line_number}: row lacks {field!r}")
            if collection == "verified" and row.get("collection") != "verified":
                raise PoolError(
                    f"{path}:{line_number}: Verified row {row.get('instance_id')!r} "
                    f"lacks its collection marker "
                    f"(collection={row.get('collection')!r}); every Verified "
                    f"subject must be marked collection: verified"
                )
            row["collection"] = collection
            rows.append((row, str(path)))
    return rows


def _check_duplicates(rows):
    """Fail on an issue id that appears twice, so one issue is never measured
    twice and inflates the baseline."""
    seen = {}
    for row, source in rows:
        instance_id = row["instance_id"]
        first = seen.get(instance_id)
        if first is not None:
            raise PoolError(
                f"duplicate issue id {instance_id!r}: seen in {first} and again "
                f"in {source}"
            )
        seen[instance_id] = source


def _table_cutoff(entry, model):
    """The table row's cutoff as a date; a hand-added row must be a date."""
    try:
        return date.fromisoformat(entry["cutoff"])
    except (TypeError, ValueError) as error:
        raise PoolError(
            f"cutoff {entry['cutoff']!r} for model {model!r} is not a date; "
            f"table cutoffs are YYYY-MM-DD"
        ) from error


def build(snapshot, verified, model, out):
    """Build the pool manifest; returns the counts the summary prints."""
    entry = CUTOFFS.get(model)
    if entry is None:
        raise PoolError(
            f"model {model!r} is not in the cutoff table: add its cutoff date "
            f"and the page it was read from to CUTOFFS in pool.py; the build "
            f"refuses to guess a cutoff"
        )
    if snapshot is None and verified is None:
        raise PoolError("no snapshot given: pass --snapshot and/or --verified")
    rows = []
    if snapshot is not None:
        rows.extend(_read_snapshot(snapshot, "live"))
    if verified is not None:
        rows.extend(_read_snapshot(verified, "verified"))
    _check_duplicates(rows)

    cutoff = _table_cutoff(entry, model)
    kept = []
    dropped = 0
    for row, _source in rows:
        test_patch = row.get("test_patch")
        if not isinstance(test_patch, str) or not test_patch.strip():
            dropped += 1
            continue
        verdict, reason = _verdict(row, model, cutoff, entry)
        manifest_row = {
            "instance_id": row["instance_id"],
            "repo": row["repo"],
            "base_commit": row["base_commit"],
            "patch": row["patch"],
            "test_patch": row["test_patch"],
            "problem_statement": row["problem_statement"],
            "collection": row["collection"],
            "model": model,
            "cutoff": verdict,
        }
        if reason is not None:
            manifest_row["reason"] = reason
        kept.append(manifest_row)

    out_path = Path(os.path.abspath(out))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as handle:
        for manifest_row in kept:
            handle.write(json.dumps(manifest_row, ensure_ascii=False) + "\n")
    included = sum(1 for row in kept if row["cutoff"] == "included")
    return {
        "read": len(rows),
        "dropped": dropped,
        "kept": len(kept),
        "included": included,
        "excluded": len(kept) - included,
        "out": str(out_path),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    build_parser = commands.add_parser("build", help="build the pool manifest")
    build_parser.add_argument(
        "--snapshot", help="SWE-bench-Live Python snapshot directory (Live source)")
    build_parser.add_argument(
        "--verified", help="SWE-bench Verified snapshot directory (Verified source)")
    build_parser.add_argument(
        "--model", default=DEFAULT_MODEL,
        help="the model the run names; the cutoff verdict is recomputed per row "
             "for it (default: %(default)s)")
    build_parser.add_argument("--out", required=True, help="the JSONL manifest to write")
    args = parser.parse_args(argv)
    try:
        counts = build(args.snapshot, args.verified, args.model, args.out)
    except (PoolError, OSError) as error:
        print(f"pool: {error}", file=sys.stderr)
        return 1
    print(
        f"pool: read {counts['read']} subjects, dropped {counts['dropped']} "
        f"without a fixing test, wrote {counts['kept']} rows for model "
        f"{args.model} ({counts['included']} included, {counts['excluded']} "
        f"excluded) to {counts['out']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
