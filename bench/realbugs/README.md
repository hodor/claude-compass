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
| `replay.py` | Replays the checking stations on each bug: every run starts with a confined builder session whose attempt is graded by the real fix's hidden test, and the three checking stations judge that attempt's diff. Documented below. |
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
  the search once N candidates are kept; `--per-repo-max N` keeps at most N
  from any one repository, so one large repository cannot fill `--target`.
  Without `--repos-list` one global
  search across public Python repositories runs instead, the mode the paced
  search replaces.
- A changed file under a `tests/` folder is a test file; every other changed
  file is a source file. The source-file changes become `patch` and the
  test-file changes become `test_patch`, so the fix and its proving test
  stay separate from the first byte.
- `verify` clones each row's repository from `--repos` (`owner/name` at
  `DIR/owner__name`) at its base commit under the marked root (`--root`,
  default `D:/compass/compass-realbugs`), applies the test patch, runs the project's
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
  repository the list gives no install command gets the default installs
  computed from its copy's `pyproject.toml` (read with `tomllib`): pip
  upgraded, `pip install -e .[test]` when a `test` extra exists else
  `pip install -e .`, then the `test`, `tests`, `testing` and `dev` groups
  of PEP 735 `[dependency-groups]` through `pip install --group` and of
  pdm's `[tool.pdm.dev-dependencies]` through `pip install`, with editable
  and local path entries left out; pytest is installed last when it is
  still missing. After the installs, a test command that runs pytest is
  preceded by `python -m pytest --version`; a copy where that fails is
  skipped with a reason naming the missing test runner, never rejected.
  Repositories that name install commands keep exactly those commands.
- Kept rows are written by `write_snapshot` as `--out/mined.jsonl`, one
  JSON object per line in the pool's snapshot format: `instance_id`
  (owner__name-issue), `repo`, `base_commit`, `patch`, `test_patch`,
  `problem_statement` and `created_at`. `pool.py build --snapshot --out`
  reads them as the Live collection. The non-kept verdicts land in
  `--out/verify-log.jsonl`, one record per row with its reason.

`tests/test_mine_repos.py` pins the paced per-repository search, its pause,
backoff and target stop, and the live-repos command mapping, beside the
checkpointed `tests/test_mine.py` suite.

## replay.py

### Usage

```
python bench/realbugs/replay.py run --pool bench/runs/realbugs/pool.jsonl \
    --tasks bench/runs/realbugs/tasks/ --runs 3 \
    [--root DIR] [--private-root DIR] [--claude-cmd CMD] [--repos DIR] \
    [--commands-from FILE] [--test-workers N] [--jobs N]
```

- Every run index starts with a `builder` station: one session that tries to
  fix the bug from its task in a confined blind copy, on the volume model,
  with no web tools and never the fix, its test or a grading path in the
  prompt. The session is confined exactly like every other station's: deny
  rules in the copy's own settings name the grading copy and the repos
  clones, and the finished session's transcript is audited for reads outside
  the copy.
- After the builder ends, the attempt is graded by the real fix's hidden
  test before any check sees it: the attempt is committed into the copy's
  own history, a blind clone of the copy has the row's test patch applied,
  and the repository's test commands run in that clone with the copy's own
  environment (`--commands-from` supplies the commands; a repository the
  file names no test commands for runs the test patch's files through
  pytest). The builder record carries `attempt_diff`, the absolute path of
  the saved diff (empty for no-change, which saves none), and
  `attempt_grade`, one of `passes-hidden-test`, `fails-hidden-test`,
  `no-change` or `not-built` (the last with its reason in
  `attempt_reason`).
- The mechanical `tester-pre` runs once per bug, in run 1, since its
  inputs (the buggy and the fixed state) are the same in every run.
- It runs the repository's test modules: python
  files under a tests folder whose names match the repository's
  `test_files` globs in the commands file, else pytest's default
  `test_*.py` and `*_test.py`. Sample inputs kept under a tests folder,
  such as a linter's functional test data, are not run as tests.
- The three checking stations of that run (`builder-review`,
  `tester-post`, `validator`) judge the attempt's saved diff, never the
  untouched files and never the attempt's grade. A no-change or not-built
  attempt skips its run's three checks, each recorded `skipped`, so no check
  ever judges the unfixed files. The review runs one session carrying both
  review charters.
- `tester-pre` runs mechanically: the repository's existing tests on the
  buggy state and on a fixed state built from the pool's fix patch.
- Each station runs `--runs` times per bug (default 3; the final-check
  measure passes 10), each run on its own copy under the marked root. A
  row whose clone cannot be resolved, or whose task file is missing, gets
  one failed record per station run naming the reason. Progress is one JSON
  record per station run in `<pool dir>/progress.jsonl`, and a killed batch
  resumes from it; a usage limit stops the batch with exit code 3, an
  unreachable model with exit code 4.
- `--test-workers N` hands every mechanical `tester-pre` pytest batch to
  pytest-xdist as `-n N` (the install commands put xdist in each copy's
  environment); with the default 1 pytest runs without `-n`.
- `--jobs N` schedules up to N bugs at once on worker threads: a run index's
  `tester-pre` rides alongside its `builder`, the three checking stations of
  a run start side by side once the builder record is appended, and one
  bug's run indexes overlap. Each station keeps its own copy and subfolder
  exactly as in the sequential run. Its default 1 keeps the exact sequential
  order: builder, tester-pre, review, tester-post, validator, per run index.
  Progress appends, saved work files and report lines serialize through one
  lock, so concurrent jobs never interleave a progress.jsonl line; a usage
  limit or an unreachable model in any worker stops new starts, lets the
  running work finish and exits 3 or 4 as above, and any other worker error
  propagates. Resume semantics are unchanged: done keys are skipped and a
  recorded builder is read back from progress.

`tests/test_replay_attempt.py` pins the attempt contract: the builder prompt
carries the task and never the fix, its test or a grading path; the attempt's
change reaches the three checking stations of its own run and no other run's;
an attempt that fixes the fixture passes the hidden test and one that does
not fails it; a no-change attempt records `no-change` and skips its run's
checks; no prompt ever carries the attempt grade. `tests/test_replay_parallel.py`
pins the parallel batch with monkeypatched station functions: `-n N` reaches
the pytest command only when `--test-workers` is above 1; `--jobs 1` keeps
the exact sequential order; a checking station never starts before its run's
builder record is appended and never for a skipped builder grade; progress
lines stay whole JSON under concurrency; a usage limit in one worker returns
exit code 3 and starts nothing new; a parallel resume skips the done keys.
