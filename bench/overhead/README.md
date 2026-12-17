# Overhead harness

Repo-local tooling that measures how many tokens Compass adds to a real build. Not part of the plugin distribution; nothing here writes to `../../plugin/`.

## Modules

| File | Purpose |
|---|---|
| `sandbox.py` | Throwaway projects under a projects root: `new`, `list`, `keep PROJECT --to DIR`, `discard PROJECT [--config-dir DIR]`. |
| `launch.py` | One isolated headless `claude -p` session, started with no console window on Windows; reads `stream-json` and classifies the end as `done`, `failed` or `usage-limit`. |
| `records.py` | Counts a session's tokens, adds list-price weights, appends one allowlisted row to the private records. |
| `variants.py` | `make <part>` creates a git worktree of HEAD with `variants/<part>.patch` applied and committed and prints its path; `discard <part>` removes it. |
| `pilot.py` | The pilot: probe, frozen topics, judged builds, report; `--arms` and `--topics` replay pool topics in chosen arms, variants included. |
| `ablation.py` | The station ablation by planted defects: `pick` draws finished tasks of kept pilot builds by letter, `run` plants one defect per task and replays each checking station on it, `report` prints which station caught each defect and which stations are lighter-eligible per letter. |
| `spread.py` | The per-part spread of a variant pilot: per pair of builds (run i of the variant against run i of full Compass on the same topic) the difference in goal share, weighted tokens and station spawns; the within-topic spread, the ablation batch size at the estimate and the upper 80% bound, the noninferiority verdict, the builders' review share; capped, failed, unjudged and unpaired builds listed apart. Aggregates only, topics by letter. |
| `token_profile.py` | Where a build's tokens go, read from its session transcripts; `--by-agent` prints the mean and median weighted tokens per launch of each subagent type and each source family's share; `--json` saves the profile. |
| `compare.py` | `compare.py BEFORE AFTER`: per agent type, the mean weighted tokens per launch in two folders of saved profiles, the change and a bootstrap 95% interval over sessions (fixed seed). |
| `conventions_measure.py` | `measure --repo PATH [--vault PATH] [--out FILE]` counts clean tasks, untied fixes and station retries; `compare BEFORE AFTER` pairs saved task histories. |
| `grade.py` | `prepare` copies four judged pilot builds (two per arm) under neutral names and writes a grading sheet for each; `score` compares the filled sheets with the judge. |
| `attribute.py` | Reconciles each pilot build's run-log total with the sessions' `cost-state` totals and the deduplicated assistant records and names the cause of each gap; lists the attachment kinds that reached the model; rebuilds one session's requests; runs the ablation calls and the console exporter probe; writes the report section and discards the pilot projects. |
| `probe.py` | Ground-truth probes over recorded compaction points: `find`, `build`, `ask`, `grade`, `report`. |
| `probe_judge.py` | A judge for the probes' free-text answers: `judge`, `report`, and a hand-graded agreement sample, `sample` and `agreement`. |
| `tests/` | pytest suite. `tests/fake_claude.py` replays canned `stream-json` in place of `claude`. |

Standard library only. Run the suite from the repository root:

```bash
python -m pytest bench/overhead/tests -q -p no:cacheprovider
```

## Projects

`sandbox.py` keeps projects in `D:\compass\compass-overhead\projects` on Windows and `/var/tmp/compass-overhead/projects` elsewhere (`--projects-root` overrides). `new` refuses a root that has a `CLAUDE.md` in it or in any folder above it, since that file would load into every session below, and a root that holds entries but no marker. A project is a folder named `proj-` and six hexadecimal digits, its own git repository.

`keep` and `discard` act only on a project folder that is a direct child of a projects root: a folder holding the marker `new` writes, and the named root when `--projects-root` is given. A link is refused. Anything else is refused before the disk is touched. `discard` deletes the folder (read-only git objects included) and runs `claude purge <path> --yes` under the sandbox Claude config.

## Isolation

Every session runs with:

- `CLAUDE_CONFIG_DIR` set to `<private root>/claude-config` and `--setting-sources project,local --strict-mcp-config`.
- `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN`, `GH_TOKEN` and `GITHUB_TOKEN` removed from the environment, with every variable that selects another provider, endpoint or model (`ANTHROPIC_BASE_URL`, `ANTHROPIC_MODEL`, `ANTHROPIC_DEFAULT_*_MODEL`, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`, `AWS_*`) and the variables that point git at a repository (`GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE` and kin), so a build bills the subscription and acts on its own project.
- `DISABLE_AUTOUPDATER=1`, `PIP_REQUIRE_VIRTUALENV=1`, `GH_CONFIG_DIR` set to an empty sandbox folder and `DSH_HOME` set to a path that does not exist.
- The VS Code and Cursor install folders (matched by whole folder name) removed from `PATH`.

A session starts only when `git status` reports `plugin/` clean (and, with `plugin=True`, present); a `timeout` kills the session's whole process tree; the result carries the repository's HEAD sha. With `plugin=True` the session loads `<repo>/plugin`.

## Ending a session

| Status | Evidence |
|---|---|
| `usage-limit` | a `rate_limit_event` with status `rejected`; or a `result` event with `api_error` `usage_limit_reached`; or exit 1 with empty stdout and a newest project transcript, written since the session started, whose last entry has `isApiErrorMessage` true |
| `model-unreachable` | the last `result` event is an error with an empty `modelUsage` and no `api_error_status`: no request got an HTTP answer, as when the sandbox sign-in has expired. `ablation.py run` stops on it with exit 4; sign the sandbox config in again (`CLAUDE_CONFIG_DIR=~/.compass/overhead/claude-config claude auth login`) and run the same command to resume |
| `done` | exit 0 and the last `result` event is not an error |
| `failed` | anything else |

`subtype` is never consulted, and text is never searched for limit words.

## Records

The private root is `~/.compass/overhead/`. `record_session` appends one row per session to `records/<machine id>.jsonl`, where the machine id is `sensorlib.machine_id()` from `plugin/cli`. A row holds a timestamp, the machine id, role (`build`, `human`, `topic`, `goal`, `judge`), outcome, arm (`compass`, `baseline`, a variant id `compass-minus-<part>` or null), `variant` (the id for a variant arm, else null), `build_model` (the main session's model from the first `system/init` event; without one, the model with the most output tokens over the session, which counts subagents too; null when neither is known), commit id, Claude Code version, result count, summed duration, per-model counts of `input`, `output`, `cache_read` and `cache_write` tokens, a list-price weighted total and the list of unpriced models. No topic, path, prompt, session id or model output is stored. A records folder inside a git work tree is refused.

Counting takes each stretch's last `modelUsage` totals (a stretch ends at a `/clear`, which shows as a new `system/init` event) and sums the stretches. The weight of a token is its list price relative to fresh input of the same model: output 5, cache write 1.25, cache read 0.1 (0.05 for the Opus 5.5 and Sonnet 5.5 families, 0.025 for Fable 5.1 and Mythos 5.1). A model outside the table adds no weight; its tokens are counted and its id appears in `unpriced_models`.

## Variant arms

A variant is Compass with one harness part removed, built under the arm `compass-minus-<part>` (`<part>` is `[a-z][a-z0-9-]*`). Its patch lives in `bench/overhead/variants/<part>.patch`; the first, `post-tester.patch`, removes the post-build and post-merge tester spawns from `plugin/skills/build/SKILL.md` and the "It always runs" line from `plugin/skills/autopilot/SKILL.md`, and keeps the pre-build tester.

```bash
python bench/overhead/variants.py make post-tester      # prints <variants root>/post-tester
python bench/overhead/variants.py discard post-tester
```

`make` creates a detached worktree of HEAD under `~/.compass/overhead/variants/<part>` (`--variants-root` overrides), applies the patch and commits it, so the worktree is one commit above HEAD, its `plugin/` is clean and its HEAD is what `check_plugin_clean` and `pin_commit` use. The repository's own work tree, index, HEAD and `plugin/` are never touched. A part name outside the pattern, a missing or empty patch and a patch that does not apply are refused, and a failed `make` leaves no folder and no worktree registration. Generate a patch with `git diff` against HEAD in a scratch clone, never in this checkout.

`drive.py PROJECT --arm compass-minus-<part> --repo-root <worktree> ...` runs a variant build like a Compass build from that worktree; `--repo-root` is required for a variant arm.

`pilot.py --arms ARM [ARM ...]` names the arms to build (default `compass baseline`). For each variant arm the pilot replaces any worktree left by an earlier run with a fresh one under `<private root>/variants` and passes it to `drive.py` as `--repo-root`. `pilot.py --topics ID [ID ...]` replays pool topics with their frozen goals: no probe, pick or freeze runs, an id outside the pool or without frozen goals is refused before any session, and builds already closed in the run log are not built again, so a variant replay pairs with the Compass builds a first run logged: with a variant arm named, the aggregates read those logged `compass` builds as the variant's pairs even when `compass` is not in `--arms`, without building them again. `make` first prunes stale worktree registrations, so a crash that left one does not block the next `make`. `--runs N` sets the builds per topic in each arm (default 2); `--run-log FILE` writes every event to, and resumes from, a run log of its own instead of `<private root>/pilot/run-log.jsonl`, so a single smoke build (`--runs 1`) never closes a slot of the pilot's own log. A run log inside a git work tree and fewer than one run are refused.

```bash
python bench/overhead/pilot.py --arms compass compass-minus-post-tester --topics t-1a2b3c4d t-5e6f7a8b
```

`stats.variant_pairs(topics, variant)` pairs run i of the variant with run i of the full Compass arm of the same topic; the pilot's aggregates report each variant's weighted and raw share against Compass over those pairs.

## Station ablation by planted defects

`ablation.py` measures which checking station catches a defect of a known class, per `complexity:` letter, without running whole builds.

```bash
python bench/overhead/ablation.py pick --projects-root D:/compass/compass-overhead/projects --per-letter 2 --seed 0
python bench/overhead/ablation.py run --projects-root D:/compass/compass-overhead/projects --out ~/.compass/overhead/ablation --per-letter 2 --seed 0 --jobs 2
python bench/overhead/ablation.py report --out ~/.compass/overhead/ablation
```

- **The tasks.** A kept Compass-arm build in a Python (`pyproject.toml`) or Go (`go.mod`) project gives every task whose history holds a pre-build tester commit (`test(TASK-NNN, ...): failing tests before implementation`) and exactly one builder commit whose subject starts with `TASK-NNN:`, and whose plan line carries an S, M or L letter. `pick` takes at most `--per-letter` per letter, round-robin over projects in a seeded order.
- **The defect.** One mutation on a non-test source line the builder commit added, outside strings and comments: `comparison` (`<` and `<=`, `>` and `>=` swapped), `equality` (`==` and `!=`), `logic` (`and`/`or`, `&&`/`||`) or `constant` (an integer literal plus one). The task's project is cloned under `<out>/work/`; branch `clean` is the builder commit, and branch `planted` is a commit with the builder commit's parent, message and author whose tree carries the mutation. A mutant that does not compile (`py_compile`, `go build ./...`) is dropped for the next site.
- **The stations,** each on its own copy so none sees another's work: `tester-pre` runs the pre-build tester commit's test files on the clean and planted copies and is caught when a test fails only on the planted one; `builder-review` is two sessions on `sonnet`, the style and the correctness charter of the builder agent's code-review step, ending in `FINDING <file>:<line>: ...` lines, caught when a finding sits within three lines of the site or names its enclosing function; `tester-post` is a `tester` agent session in post-build mode, caught when a test file it wrote or changed fails on the planted copy and passes on the clean one; `validator` is a `validator` agent session on the task, caught when its report shows a failure (`stationlib.parse_report`) and names the site.
- **The rule.** Per letter, a station is lighter-eligible when every defect it caught was also caught by another station, and at least one defect of that letter was caught at all. Defects no station caught are counted apart: some mutants change no behaviour.

Sessions start through `launch.run_session` (`--strict-mcp-config`, no console window, the tools each agent needs in `--allowedTools`). Progress is kept per task and station in `<out>/progress.json`; the same command resumes, a progress file of another seed or batch size is refused, and a usage limit exits 3. `<out>` inside a git work tree is refused. Each session's reply is kept under `<out>/work/<task>/replies/` for audit; the report prints ids, letters, classes and verdicts only.

## Comparing launches

`token_profile.py PROJECT --by-agent --json` saves one profile per build, with a `by_agent` table: for each `subagent:<type>` the session count, the mean and median weighted tokens per session, every session's weighted tokens, and the share of each source family. `compare.py BEFORE AFTER` pools the sessions of every profile in each folder and prints, per agent type, the launches and the mean weighted tokens in each set, the change, and a 95% bootstrap interval of the change in the mean (2000 resamples, seed fixed). A type seen in one set only shows no change, and an interval needs two sessions on each side. Agent types that Compass does not ship print as `(other)`.

Pass `--outcomes-before DIR --outcomes-after DIR` to guard the comparison with outcomes. Each folder holds one JSON file per build: a judge verdict (`counts` of goals scored `met`, `partly met`, `not met`) and the build's test result (`recorded.builder_tests`, or a top-level `tests`). When the sets' summed goal counts or test tallies differ, the report prints `outcome differs` and no token comparison.

Add `--margin FRACTION` to replace that exact-equality check with a noninferiority check. The two outcome folders pair their builds by file name (`--outcomes-before` holds the full arm, `--outcomes-after` the variant). Per pair the difference is the share of goal items met in the variant minus the share met in the full arm. The report prints a one-sided 95% bootstrap lower bound of the mean difference (2000 resamples, seed fixed) and the pair count: `not worse` when the bound is strictly above minus the margin, otherwise `worse` and no token comparison. Fewer than two pairs, folders that name different builds, and a margin outside 0 to 1 are refused. Without `--margin` the exact-equality check above applies unchanged.

## Measuring convention follow-ups

Run the counter on each repository in the same pilot pool, saving each result outside the measured repository and vault:

```bash
python bench/overhead/conventions_measure.py measure --repo /path/to/project --out /path/to/results/before.json
python bench/overhead/conventions_measure.py measure --repo /path/to/project --vault /path/to/project/.compass --out /path/to/results/after.json
python bench/overhead/conventions_measure.py compare /path/to/results/before.json /path/to/results/after.json
```

The counter reads commits reachable from HEAD in oldest-first topological order. A task id is the complete `TASK-` plus digits before the opening colon; ids in bodies or elsewhere in a subject do not create tasks. Tester subjects begin with `test(`, or with `pre-build` or `post-build` and contain the whole word `test` or `tests`. Housekeeping subjects begin with `chore`, `docs`, `sync`, `archive` or `merge`; the exclusion reads the start of the whole subject, so a `TASK-NNN:` subject whose description opens with one of those words stays eligible. The exact subject `check off in plan and active` (optional `.md` suffix) and the tester forms are excluded after a task prefix as well. A commit with more than one parent is never eligible. Mentioning tests or documentation elsewhere in a builder subject leaves it eligible.

A task with exactly one eligible commit is clean. The follow-up list prints every eligible subject of each task with rework, including its initial submission; the number of later commits is the length of that list minus one. The separate untied list contains subjects opening with a whole fix word (`fix`, `hotfix`, `repair`, `correct`) and naming no task id. Neither the sweep nor retries change the clean share.

The station log and saved results are read with a leading UTF-8 byte-order mark removed, and the report is written as UTF-8 with replacement for characters the console cannot show. The station reader accepts a project root or its `.compass` folder as `--vault`; it defaults to the measured repository. It reads `meta/station-log.jsonl` in the vault, counts each `fix-cycle` row for a measured task, and gives tasks without rows zero retries. A missing log is marked absent; a malformed or unreadable log fails the command. Missing rows provide no evidence about unlogged in-session repairs.

JSON results contain `tasks` (task ids mapped to ordered records with `sha`, `subject` and a `change` fingerprint), `clean` (clean task ids), `share` (a fraction, or null with no tasks), `followups` (task ids mapped to all subjects of rework tasks), `untied` (short-sha/subject records), and `retries` (counts by task id). Each fingerprint covers the changed file modes, paths and before/after blob ids; merges use the first-parent diff. `has_history` and `station_log_available` distinguish missing observations from recorded counts. Snapshots contain original subjects; keep private project snapshots outside this checkout. The public baseline contains anonymized counts and reviewed classification evidence.

Comparison prints the after-minus-before clean-share difference for all tasks and separately for paired tasks. A paired task is changed when its ordered eligible subjects or change fingerprints differ, including amended content with the same subject. Commit hash changes alone do not count because timestamps and unrelated ancestor commits also change hashes. Tasks on one side only are named. Pair results within the same build or topic before pooling: task ids are local to a repository. Pool counts by summing clean and total tasks, then divide those sums. No confidence interval is inferred; the research's build-count estimate concerns goal share and supplies no variance estimate for this measure.

`conventions-baseline.md` records the measured before side and the hand classification of each later eligible commit. Inspect each diff, assign one primary kind from `functional fix`, `balance retune`, `test update`, `style`, `docs` or `refactor`, and record mixed content in the evidence column. The kind totals are sums of those hand calls. Repeat the command on the same pool after conventions have grown through pilot work; human acceptance of the classifications and an after measurement are separate from the counter's automated checks.

The counter leaves the measured repository and station log unchanged. Git ownership trust is scoped to each read command. An invalid work-tree path exits with one error line and status 1. An unborn repository prints `no history` and exits 0. Empty task sets have an unavailable share. An output path inside the measured work tree, its git metadata or the supplied vault is refused.

## Grading by hand

`grade.py prepare` picks two builds per arm from the pilot run log (builds that ended human-done first, and one build stopped by a cap for the Compass arm when there is one), copies each as the judge's copy is made (no `.git`, `.compass`, `.claude`, `CLAUDE.md`, no Compass lines in `.gitignore`) without dependency and cache folders, with the text of every file scrubbed of document ids (`SPEC-`, `TASK-`, `PLAN-`, `ADR-`), `.compass`, `.claude`, `CLAUDE.md` and arm labels, and refuses a project with a file name that shows Compass. The copies are `<private root>/grading/grade-1` to `grade-4`, each with a sheet `grade-N.md` beside it listing the frozen goal items. The map from a name to its build is `<private root>/grading-key.json`; it is read only by `score`. Mark each item `met`, `partly met` or `not met` on its `mark gN:` line, write `yes` or `no` on the `keep:` line, then run `grade.py score`. It refuses a sheet with a blank or unknown mark, compares each mark with the judge's score for the same item, writes the section "Agreement with your grading" into the pilot report (counts only, topics by letter) and prints the projects marked keep. The per-item judge scores come from the verdict files under `<private root>/topics/verdicts/`, matched to the run log's judged events by counts and order.

## Reconciling the records

`attribute.py measure` reads the pilot run log and each build's transcripts and stores aggregates under `<private root>/attribution/result.json`. Per build it sets three totals side by side: the run log's, the sessions' `cost-state` totals, and the sum of assistant records deduplicated by message id over the session, its `subagents/` files and its setup session (capture workers are listed apart). A gap is named when the transcript shows its cause: an unfinished turn (a session killed at a cap writes no `cost-state`, and its last turn never reached a `result` event), an auxiliary request (a model's input and output tokens in `cost-state` that no assistant record carries; inferred when the build wrote no `cost-state` and made web calls), a compaction, or a resume. A build agrees when what remains is within 0.5% of the logged total.

`ablate` runs `claude -p "hi"` in a bare project and in projects holding one Compass file each (a rules file, a skill, an agent definition) and gives each file's real first-request tokens beside its bytes divided by 4; `otel` tries the console OpenTelemetry exporter once; `report` writes the results as one section of the pilot report; `discard` removes every project under the projects root except those named with `--keep`, and only when that section is committed.

## Compaction probes

`probe.py` measures what a compaction keeps. It reads Claude Code transcripts (never writes them) and stores everything under `<private root>/probes/`, a folder refused inside a git work tree. Its transcript readers are its own code, apart from `plugin/cli/sessionslib.py`, so the readers that build the carried session state never grade it. A POINT is `<transcript path>#<boundary line index>`.

| Command | What it does |
|---|---|
| `--private-root DIR find --project-dir DIR` | Lists the compaction points of a project folder, its session transcripts and the subagent transcripts under each session's `subagents/` folder: POINT, trigger, pre tokens, post tokens (tab separated). A point's history is the records on its boundary's side, so a subagent transcript, whose records are all sidechain records, builds from its own records. |
| `build POINT` | Freezes the probe set from the history before the boundary: the edited paths (`artifact`, with `expected_recent`, the paths edited after the last earlier boundary on the point's side, or all of them when there is none), up to two literals from failing tool results (`recall`: the last exception line and the last `N failed` count), the last `TASK-N` or `PLAN-N` id the assistant named (`continuation`), and the last `AskUserQuestion` with the option chosen (`decision`). A probe with no source is absent. A second build of a point is refused, except for a key frozen without `expected_recent`: that build adds the field and changes nothing else. |
| `ask POINT --arm host-summary\|none\|mechanical\|compass\|before\|handoff\|recompact\|recompact-task` | Runs one `--tools ""` session on the point's model in a fresh sandbox project (two for `handoff`, `recompact` and `recompact-task`). `before` carries no text: it resumes the point's history, rebuilt as a session of that project as `rebuild` writes it, so the model holds the history from the last earlier boundary on, as the host loads it. `handoff` resumes the same rebuilt history as a writer asked to write a handoff from step 6 of `plugin/skills/handoff/SKILL.md` (its instruction and template), with the four sections `session-state --format handoff --until <boundary index> --at <commit>` prints for the point to paste verbatim; a second, fresh session answers the questions holding that handoff alone. Its record stores the handoff, the pasted sections and the writer's tokens beside the answerer's; a point whose sections cannot be rendered is a no-state point. A resumed session's tokens are read from its result event's `usage`, since its `modelUsage` also counts the usage the resumed history recorded. `host-summary` carries the `isCompactSummary` record after the boundary; `none` carries nothing; `mechanical` carries the state block alone; `compass` carries the host summary followed by the block (the order a Compass session holds them after a compaction), or the summary alone at a subagent point, where the SessionStart hook prints nothing. `recompact-task` resumes the rebuilt history with `--input-format stream-json` and `/compact` as its one message, a PreCompact hook registered through `--settings` printing what `session-state --hook` prints for a PreCompact event on the rebuilt transcript, run in the sandbox project with `CLAUDE_PROJECT_DIR`, `CLAUDE_CODE_SESSION_ID` and `COMPASS_WORKER_SESSION` removed and `.compass/active.md` as it stood at the boundary's commit; a second, fresh session answers holding the summary that compaction appended to the rebuilt session, followed by the block. `recompact` is its control: the hook prints the text `session-state --hook` prints for an empty transcript, the kept items with no task line. At a subagent point both compact with no hook and carry no block, as the Compass hooks print nothing for an agent. Their records store the hook text, the new summary and the compaction's tokens beside the answerer's; a compaction that appends no summary ends the ask with a session error. The block is what `python <repo root>/plugin/cli/compass session-state --transcript <point transcript> --until <boundary index> --at <commit> --format block` prints, run in the point's working folder with `CLAUDE_PROJECT_DIR` removed from its environment. The commit is the last one on the boundary record's `gitBranch` committed at or before the boundary's `timestamp` (`HEAD` when that branch no longer exists). With no such commit, a working folder that is gone or no repository, or a command that fails or prints nothing, the point has no state: no session starts, and `ask-<arm>.json` holds `"no_state": true` and no reply. Otherwise the reply, the session's token counts and, for a block arm, the carried block are stored. A point already asked in that arm first has its `ask-<arm>.json` and `grade-<arm>.json` moved into `superseded/<n>/` of the point's folder, n one past the highest folder holding that arm's files, so an earlier run's replies stay on disk; `grade` and `report` read only the current files. |
| `grade POINT` | Scores each stored reply (a `no_state` record is skipped and gets no grade file): artifact precision and recall over normalized paths (`./` and slash direction ignored, a reply path below the point's working folder read relative to it, the folder frozen in the key or read from the transcript), the same reply scored again as `artifact-recent` against `expected_recent` (no score when that set is empty), continuation by exact id, decision by normalized whole-word substring, and recall by normalized substring. A recall literal of the form `<Name>: <message>` scores 1 when the reply holds `<Name>` as a whole word and the first clause of the message, which is the message up to its first `,`, `;`, `: ` (a colon followed by a space or ending the message; one inside a token such as `C:\data` does not end it), ` (` or ` - ` (a message with none of these must appear whole); the `N failed` literal is matched as a count, so `13 failed` never matches `3 failed`. A reply that is no JSON object scores 0 everywhere and counts as unparsed. |
| `rebuild POINT` | Writes the records on the boundary's side that come before it as a session of a fresh sandbox project, in `<private root>/claude-config/projects/`, each record's `sessionId` set to a new id and its `cwd` to the project folder, and prints the id and the project folder separated by a tab. `claude -p --resume <id>` run in that folder with the isolated config loads the history. The transcript is only read. |
| `report` | A markdown table per arm and probe type: points, mean score, unparsed points of the arm, and mean carried tokens (a session's input-side tokens minus the `none` arm's at the same point). Its probe types are `artifact`, `artifact-recent`, `recall`, `continuation`, `decision` and `state`; `state` is, per point, the mean of its recall, continuation and decision scores (the three types are too scarce for an interval of their own) and is absent for a point with none of them. One more table per arm other than `host-summary` follows, after a blank line: for each probe type, the points graded in both arms, the mean of (arm score minus `host-summary` score) over them, and its 95% paired bootstrap interval (resampling points with replacement, `compare.SEED` and `compare.RESAMPLES`). Under 10 pairs the interval reads `too few points`. Under the tables, one line `no-state points, <arm>: N` per arm holding no-state points. Then one line `files listed by the stored blocks, <arm>: X of Y` per block arm with a stored block: the expected artifact paths the `## Files edited` sections of its blocks list, compared as the grader compares paths, against the paths the artifact probes expect, both summed over the points. Then one line `summaries naming the expected task id, <arm>: X of Y` per re-compaction arm: the points whose new summary names the continuation probe's expected id, against the points with a continuation probe and a stored summary. The report holds no path, prompt, id or answer text. |

Exit status is 0, 1 for a session that did not end `done`, 2 for a refusal or a bad argument.

### Judging the free-text answers

`probe_judge.py` grades the recall, continuation and decision answers the exact-match grader scores, reading the files `probe.py` stores. It takes the same `--private-root DIR`.

| Command | What it does |
|---|---|
| `judge POINT` | Runs one `--tools ""` session on Opus 5.5 whose prompt holds each recall, continuation and decision question of the point, its reference answer (the frozen expected value), and every distinct answer the arms' current replies give to it, numbered in an order shuffled with the point as seed, with no arm named. A reply that is no JSON object, or a value of a field missing a number, is no answer. Each answer is graded `right` (1.0), `partly` (0.5) or `wrong` (0.0); a reply missing a number or holding another word stores nothing. `judge.json` in the point's folder holds the items with their answers and verdicts, one verdict per arm and probe, a hash of each arm's judged reply, and the session's tokens; an earlier `judge.json` moves to `superseded/<n>/`, n one past the highest folder holding one. A point with no free-text probe starts no session. |
| `report` | Per arm and probe type (`recall`, `continuation`, `decision`, and `state`, their mean per point): the points, the judged mean, and the script's mean over the same answers. Then one table per arm other than `host-summary` with the judged paired differences and intervals, as `probe.py report` computes them. Then how often the judge and the script give the same score, how many answers the judge credits that the script scores 0 and the reverse, and the count of `partly` verdicts. A verdict whose arm's reply changed since it was judged is left out and counted. No answer, reference or path is printed. |
| `sample [--size N] [--replace]` | Writes `<private root>/probe-judge-sample/sheet.md`: up to N judged answers (40 by default), drawn round robin over the probe types with `compare.SEED`, each with its question, reference answer and a blank `mark N:` line, and the rules the judge followed; no arm and no verdict. The map from a number to its point folder, probe and arms is `<private root>/probe-judge-sample-key.json`, outside the sheet's folder. An existing sheet is replaced only with `--replace`. |
| `agreement` | Reads the marks written on the sheet (`right`, `partly` or `wrong`) and compares each with the judge's verdict for that answer: the answers marked, how many match exactly, and how many match on right against not right. With no mark it prints `pending`. An unknown mark is counted as unreadable. |

Exit status is 0, 1 for a session that did not end `done`, 2 for a refusal or a bad argument.
