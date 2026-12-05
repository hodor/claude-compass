# Real-bug harness

Measures Compass's checking stations on real bugs from public projects:
subjects drawn from SWE-bench-Live's Python split (the primary yardstick) and
SWE-bench Verified (a controlled second set, never reported alone), replayed
on blind throwaway copies no agent session can leak from, and graded by each
bug's real fix. Lives in `bench/`, never ships to users, and never writes to
`../../plugin/` or `../../.compass/`. Buggy or planted code never touches a
project's own files: every run works on a throwaway copy under a marked root
outside every repository, and every run ends with the byte-for-byte proof
recomputed.

## Modules

| File | Purpose |
|---|---|
| `pool.py` | Selects the subjects: keeps only subjects with a fixing test, checks each against the per-model training-cutoff table, and writes the pool manifest. Documented below. |
| `sandbox.py` | Blind throwaway copies at the pre-fix commit, the grading copy and the byte-for-byte untouched proof. |
| `taskwriter.py` | Rewrites each pool issue as a Compass task without ever showing the fix. |
| `replay.py` | Runs the four checking stations on each bug's blind copy. |
| `grade.py` | Decides caught and false alarm by what each finding claims against the real fix. |
| `stats.py` | Paired statistics with intervals and the same-answer-twice acceptance. |

## pool.py

### Usage

```
python bench/realbugs/pool.py build --snapshot bench/external/swe-bench-live \
    --verified bench/external/swe-bench-verified \
    --model claude-sonnet-4-5 --out bench/runs/realbugs/pool.jsonl
```

- `--snapshot` and `--verified` are each optional; at least one is required.
  Rows read from `--snapshot` are marked `collection: live`; `--verified`
  rows must each carry `collection: "verified"` in the snapshot, and a
  Verified row without the marker fails the build.
- `--model` names the model the run measures; the cutoff verdict is
  recomputed per row for that model. The default is `claude-sonnet-4-5`,
  the measured checker's shipped model in this harness.
- `--out` is the JSONL manifest to write; its parent folders are created.

### Snapshot format

A snapshot is a directory of `*.jsonl` files, one JSON object per line:

- `instance_id`, `repo`, `base_commit` - the issue, its repository and the
  commit before the fix
- `patch`, `test_patch` - the fix and its proving test
- `problem_statement` - the issue text the task writer rewrites
- `created_at` - ISO 8601 UTC date of the issue
- `collection: "verified"` - on rows of the Verified snapshot only

A row missing any field except `test_patch` and `created_at` fails the
build; unreadable JSON fails the build; duplicate `instance_id`s in the
build fail the build.

### The manifest

One JSON object per kept subject, with the fields grading needs kept
separate so the fix and its test stay on the measurement side from the first
byte:

- `instance_id`, `repo`, `base_commit` - as in the snapshot
- `patch`, `test_patch`, `problem_statement` - as in the snapshot
- `collection` - `live` or `verified`
- `model` - the model the run named
- `cutoff` - the verdict for that model: `included`, or `excluded`
- `reason` - on excluded rows, why: the issue predates the model's cutoff,
  or its `created_at` is unreadable

A subject with no fixing test (`test_patch` absent, empty or whitespace) is
dropped and gets no row. A subject whose issue predates the named model's
cutoff stays in the manifest marked `excluded` with its reason, so a report
can show exactly what the pool left out.

### The cutoff table

The table is data at the top of `pool.py`: per model, the cutoff date and
the page it was read from (all read 2026-12-05). Vendor dates given only to
a month are stored as that month's last day, so a subject dated inside the
named month is conservatively excluded. `deepseek-flash` publishes no
training cutoff, so its row carries BenchGecko's measured knowledge horizon
for DeepSeek V4.1 Flash, the model the project's `pricelib` resolves
`deepseek-flash` to, and its note says the date is measured.

A model the table lacks fails the build instead of guessing a cutoff. To run
another model, add its row with the cutoff date and the page it was read
from.

### Verification

```
python -m pytest bench/realbugs/tests -q
```

`tests/test_pool.py` drives the CLI above against fixture snapshots: pinned
manifest fields, the fixing-test drop, the per-model cutoff verdict with its
reason, the unknown-model failure, duplicate detection and the Verified
marker check.
