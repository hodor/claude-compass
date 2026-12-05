# Real-bug harness

Measures Compass's checking stations on real bugs from public projects:
subjects drawn from SWE-bench-Live's Python split and fresh post-cutoff bugs
mined from GitHub by `mine.py` (the primary yardstick), and SWE-bench
Verified (a controlled second set, never reported alone), replayed on blind
throwaway copies no agent session can leak from, and graded by each bug's
real fix. Lives in `bench/`, never ships to users, and never writes to
`../../plugin/` or `../../.compass/`. Buggy or planted code never touches a
project's own files: every run works on a throwaway copy under a marked root
outside every repository, and every run ends with the byte-for-byte proof
recomputed.

## Modules

| File | Purpose |
|---|---|
| `pool.py` | Selects the subjects: keeps only subjects with a fixing test, checks each against the per-model training-cutoff table, and writes the pool manifest. Documented below. |
| `mine.py` | Mines fresh post-cutoff bugs from GitHub: merged pull requests closing a post-cutoff issue, each verified in a throwaway copy before it is written in the pool's snapshot format. Documented below. |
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
    --model claude-opus-5-5 --out bench/runs/realbugs/pool.jsonl
```

- `--snapshot` and `--verified` are each optional; at least one is required.
  Rows read from `--snapshot` are marked `collection: live`; `--verified`
  rows must each carry `collection: "verified"` in the snapshot, and a
  Verified row without the marker fails the build.
- `--model` names the model the run measures; the cutoff verdict is
  recomputed per row for that model. The default is `claude-opus-5-5`,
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

## mine.py

Fills the gap the snapshot pools leave: SWE-bench-Live's newest Python bug
predates the measured models' 2026-06-30 training cutoff, so a pool built
from it alone holds no included bug. `mine.py` mines fresh bugs from GitHub
instead: merged pull requests opened after the cutoff that close a linked
issue opened after the cutoff and change both source and test files, each
verified in a throwaway copy before it is written in the pool's snapshot
format. SWE-bench-Live stays the format and the second, memorization-flagged
set.

### Usage

```
python bench/realbugs/mine.py candidates --repos-list bench/runs/realbugs/live-repos.json \
    --out bench/runs/realbugs/mined-rows.jsonl
python bench/realbugs/mine.py verify --rows bench/runs/realbugs/mined-rows.jsonl \
    --repos bench/external/clones --commands-from bench/runs/realbugs/live-repos.json \
    --out bench/runs/realbugs/mining/
```

- `candidates` reads GitHub through the `gh` CLI only: `gh api rate_limit`
  first (a spent search budget stops the run before any search call, with a
  named exit code), then the pull request search, `gh pr view` for the base
  commit and the closing issue references, `gh issue view` for the issue
  text and opening date, and the pull request files API for the changed
  files. Nothing is ever written to GitHub. Candidate rows land in `--out`
  as one JSON object per line; every skipped pull request lands in
  `<out>.skips.jsonl` with a reason naming the pull request and why it was
  skipped. A pull request opened on or before the cutoff, one closing no
  issue or a pre-cutoff issue, and one changing no test file or no source
  file are all skipped.
- `--repos-list` names a JSON object keyed by `owner/name`, the
  `bench/runs/realbugs/live-repos.json` shape: SWE-bench-Live's 223
  repositories, each with its subject count and its test command. With it,
  the miner runs `gh search prs --repo owner/name --merged --created
  >cutoff` once per repository, largest repositories first, sleeping
  `--pause` seconds (default 10) between queries. A 403 or secondary rate
  limit reply backs off one pause and retries the query once; a repository
  that stays rate-limited stops the search, the run keeps the candidates
  already mined, and the stop lands in the skips file. `--target N` stops
  the search once N candidates are kept. Without `--repos-list` one global
  search across public Python repositories runs instead, the mode the paced
  search replaces.
- A changed file under a `tests/` folder is a test file; every other changed
  file is a source file. The source-file changes become `patch` and the
  test-file changes become `test_patch`, so the fix and its proving test
  stay separate from the first byte.
- `verify` clones each row's repository from `--repos` (`owner/name` at
  `DIR/owner__name`) at its base commit under the marked root (`--root`,
  default `C:/compass-realbugs`), applies the test patch, runs the project's
  own install and test commands with the copy as the working directory, and
  keeps the row only when the proving test fails on the base commit and
  passes with the fix applied. A test that passes on the buggy state is
  rejected as not proving the fix; an environment that cannot be built is
  skipped with its reason; a row is never kept unverified. The copy is
  deleted before the run moves on, and at startup every copy a killed run
  left under the root is deleted first.
- `--commands-from` names the same live-repos list file: each repository's
  `install` and `test` entries are shell command strings, split into argv
  lists and run in order with the copy as the working directory. A
  repository the list gives no install command installs with
  `pip install -e .[test]`, its test extras.
- Kept rows are written by `write_snapshot` as `--out/mined.jsonl`, one
  JSON object per line in the pool's snapshot format: `instance_id`
  (owner__name-issue), `repo`, `base_commit`, `patch`, `test_patch`,
  `problem_statement` and `created_at`. `pool.py build --snapshot --out`
  reads them as the Live collection. The non-kept verdicts land in
  `--out/verify-log.jsonl`, one record per row with its reason.

`tests/test_mine_repos.py` pins the paced per-repository search, its pause,
backoff and target stop, and the live-repos command mapping, beside the
checkpointed `tests/test_mine.py` suite.
