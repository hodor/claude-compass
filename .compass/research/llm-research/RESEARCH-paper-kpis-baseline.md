---
title: "Ideas from 14 papers, and how we will know each one made Compass better"
type: research
status: complete
approved: 2026-12-05
area: methodology
tags: [kpi, baseline, verification, testing, measurement]
ideas: ["[[IDEA-003-we-need-this-and-a]]", "[[IDEA-004-ideally-you-need-to-get]]", "[[IDEA-005-we-need-to-get-compass]]", "[[IDEA-006-we-sshouled-never-have-buggy]]"]
created: 2026-12-04
updated: 2026-12-05
summary: "nine ideas for Compass from 14 papers in the knowledge home; each idea is judged by the same measure its paper used, run on Compass: most papers measured on real bugs with their fixing tests (SWE-Bench-Live, SWE-bench, Defects4J), so those sets become the yardstick; planted bugs stay a quick check, where today Compass's checks catch 82% and the tests written before the code 43%"
---

# Ideas from 14 papers, and how we will know each one made Compass better

```mermaid
flowchart LR
  P["Each paper's own measure<br/>and data set"] --> S["Same measure<br/>run on Compass"]
  S --> B["Before the change"]
  S --> A["After the change"]
  B & A --> D["Difference on the same<br/>bugs or tasks"]
```

> [!success] Approved 2026-12-05: every idea is tried, each judged by the measure its paper used, with the human's concerns below handled in each measure.

## The shared yardstick: real bugs with their fixing tests

Three of the papers measured on the same kind of data: real bugs, each with the test that proves the fix. Compass uses the same sets.

| Set | What it holds | Used by |
|---|---|---|
| SWE-Bench-Live | Python bugs from GitHub issues filed after January 2024, each with its fixing test; newer than the models' training, so they cannot be remembered | *Less Is More* (33 of its subjects) |
| SWE-bench Verified | 500 Python GitHub issues people checked as solvable, each with its fixing test | *Confidence vs. Competence* |
| Defects4J, ConDefects | 851 Java bugs, ConDefects collected after the models' release | *Mutation Testing* |

The agents see the code before the fix and never the issue or the fix. A test **catches** the bug when it fails on the buggy code and passes on the fixed code; a finding catches it when it points at the lines the fix changed. A test that fails on the fixed code is a **false alarm**. No one has to judge whether a finding was valid: the real fix decides.

**Planted bugs** stay as a quick check that a change broke nothing, minutes per run. Today Compass's checks catch 36 of 44 planted bugs (82%); 56 more are running.

## 1. Tests written before the code: write them per small piece

- **Paper:** *Less Is More: Failing Test Generation with Large Language Models* (2026, moderate). Splitting a program into small pieces and writing tests for each piece found twice as many bugs (recall 66% against 31%).
- **How the paper measured it:** on 300 buggy programs, 100 of them real bug-introducing commits from SWE-Bench-Live. Each generated test was sorted by hand into kinds; it counts as correct only when it fails on the buggy code and passes on the fixed code. Recall = correct failing tests found / bugs; precision = correct / all failing tests; false alarms = tests that fail on correct programs. Four repeats per program.
- **Same measure on Compass:** the pre-build tester gets the spec of each SWE-Bench-Live bug's task and the code before the fix. Recall, precision and false alarms are counted the same way; the fix and its test replace the hand sorting.
- **We know it helped when:** recall rises 10 points or more with precision not lower.
- **Today:** real bugs not measured; planted bugs 43% (19 of 44), 6 of 14 on large tasks.

## 2. Code review: a small panel, with findings that name the fix

- **Papers:** *Hallucination to Consensus* (2026, moderate): a panel of model reviewers whose reasons a curator weighs. *More than a Judge* (2026, moderate): feedback naming the failed rule and the fix.
- **How the papers measured it:** *Hallucination to Consensus* counted **oracle correctness**, the share of a test suite's assertions that match the intended behaviour, on 260 Java methods, on correct code and on code with injected bugs, three repeats; the panel scored 21 points above the best earlier tool. It measured tests, not code review. *More than a Judge* scored 20 testers' reports before and after feedback: a checklist score and the share of requirements their tests covered; reports improved 6% to 28%.
- **Same measure on Compass:** two measures. Oracle correctness of the tests Compass's testers write, run on the fixed version of each real bug: an assertion that fails on correct code is wrong. And the review's own record on the real bugs: bugs caught and false alarms. From *More than a Judge*: the share of a spec's numbered requirements that the tests cover, before and after the builder acts on review feedback.
- **We know it helped when:** review catches 5 points more real bugs with no more false alarms and no higher cost; requirement coverage rises.
- **Today:** real bugs not measured; planted bugs 80% (35 of 44), 4 caught by review alone.
- **Which models:** [[PLAN-038-cheapest-model-routing]] sends each task to the cheapest model that fits; choosing models per project or for all projects is IDEA-005.

## 3. Tests written after the code: aim them at bugs the tests miss

- **Paper:** *A Comprehensive Study on Large Language Models for Mutation Testing* (2026, strong). Small bugs written by a model resemble real bugs far more than bugs made by fixed rules.
- **How the paper measured it:** **real bug detection rate** on 851 real Java bugs: on the fixed code, a set of model-written bugs "detects" a real bug when one of them is caught by the same tests that catch the real one. 76% of real bugs against 44% for rule-made bugs. Also counted: how many model-written bugs fail to compile, duplicate another or change nothing (32, 9 and 4 points worse than rules).
- **Same measure on Compass:** the same rate on SWE-Bench-Live bugs, with Compass's cheaper model writing the bugs: it shows whether its bugs are realistic enough to steer the tester, before any tester change. Then the tester's recall on the real bugs (section 1's measure).
- **Buggy code never leaks:** the bugs exist only in a throwaway copy outside the project folder; the project is compared byte for byte before and after each run and any difference fails the run; a killed session leaves only a copy, which the next run deletes.
- **We know it helped when:** the cheaper model's bugs detect at least 60% of the real bugs, and the tester's recall then rises 10 points.
- **Today:** real bugs not measured; planted bugs 66% (29 of 44).

## 4. Security and speed rules for the agents that write code

- **Paper:** *Agent READMEs: An Empirical Study of Context Files for Agentic Coding* (2026, moderate). Of 2,303 agent instruction files, 15% mention security and 15% speed.
- **How the paper measured it:** the share of files holding each kind of instruction, from 332 files labelled by two people (80% agreement). Whether a rule works was measured in two case studies: the **violation rate** of one rule, lines breaking it / lines it applies to, in agent-written code before and after the rule was added.
- **Same measure on Compass:** the violation rate, before and after the rules, for each security and speed rule on the lines Compass agents write across the same set of tasks; a code scanner counts the violations, so no one reads the code.
- **We know it helped when:** the violation rate falls by half with tests still passing.
- **Today:** not measured; Compass's agent instructions hold no security or speed rule.

## 5. The final check: give it only the code that matters

- **Paper:** *Arash* (2026, moderate). Showing the model only the lines that lead to a failure found the right cause more often with half the tokens.
- **How the paper measured it:** 34 real crashes; a tool is correct on a crash when it names the right cause in at least 8 of 10 repeated runs; recall = crashes correct / 34 (85% against 56%). Token saving = 1 minus the geometric mean, over crashes, of its tokens divided by the baseline's (47% saved). Paired significance tests.
- **Same measure on Compass:** the final check run 10 times on each real bug; correct when at least 8 of 10 runs point at the lines the fix changed; tokens compared the same way.
- **We know it helped when:** tokens fall 20% or more with recall not lower.
- **Today:** about 18,000 output tokens per planted bug, the final check about half; it catches 61% (27 of 44).

## 6. Cost per solved task

- **Paper:** *Automated Prompt Engineering for Cost-Effective Code Generation* (2026, moderate).
- **How the paper measured it:** pass@1, the share of problems solved on the first try by tests, on 3 sets of 139 to 974 problems; and **ATSP**, extra tokens per extra problem solved: (tokens of the method minus tokens of the plain model) / ((share solved by the method minus share solved by the plain model) x problems).
- **Same measure on Compass:** ATSP with today's Compass as the plain model: extra tokens per extra real bug caught. Compass today compares tokens only after checking results did not drop; it never divides by the extra work solved. Sections 2, 3 and 5 report it.
- **A deeper review of Compass against this paper** would cover its main method, rewriting prompts and keeping the best scorer; that is a separate research task.

## 7. Notice a vague spec instead of guessing, without needless questions

- **Papers:** *Confidence vs. Competence* (2026, moderate) and *ELISA* (2026, moderate).
- **How the papers measured it:** *Confidence vs. Competence* removed cues (steps to reproduce, the error trace) from 146 SWE-bench issues and counted the issues solved, measured by the issue's own fixing test: success fell up to 9 points. It then compared each model's own rating of how clear the issue was with its real success; the ratings barely moved with success (correlation at most 0.2), and models called 96% of issues clear where people called 62% clear. *ELISA* had clients rate each interview question 1 to 5 for clarity and relevance, and two experts count statements in the final requirements that came from nowhere.
- **Same measure on Compass:** SWE-bench Verified issues as task specs, each complete and with one cue removed. Counted: tasks solved by the fixing test, how often the agent asks, and whether its asking tracks the drop in success. Every question asked on a complete spec counts as needless. From *ELISA*: statements in a spec that trace to nothing you said.
- **We know it helped when:** on specs missing a cue, success falls less than today; on complete specs, the agent asks on no more than 1 in 10.
- **Today:** not measured.

## 8. Fix loops: remember what failed, and stop when stuck

- **Papers:** *A-ProS* (2026, moderate), *"Should I Give Up Now?"* (2026, moderate), *Understanding the Design Decisions of RAG Systems* (2026, moderate).
- **How the papers measured it:** *A-ProS*, on 367 judged programming problems: the share solved within 1, 2, 3 and 4 tries; the **error repetition rate**, retries that fail the same way as the try before; and checks spent per solved problem. Keeping the history of failed tries solved 8 to 11 points more and cut repeated failures up to 3.5 times. *"Should I Give Up Now?"* coded each model answer as kept in the code, kept with extra work, or thrown away, across 26 developers. *RAG Design Decisions* measured pass@1 with and without examples in the prompt, paired tests.
- **Same measure on Compass:** builder tasks solved within 1 to 4 tries, the error repetition rate (a retry failing the same tests as the try before), and checks per finished task; the share of each try's code kept in the final commit; pass@1 of the cheaper-model builder with and without worked examples. A failure that repeats across tasks becomes a lesson for the next builder.
- **We know it helped when:** 5 points more tasks pass on the first try and the error repetition rate falls.
- **Today:** about 90% of 188 past tasks needed one builder commit, a count that misses retries inside a session; the real numbers need the builder to report its tries.

## 9. Project conventions the reviewers check against

- **Paper:** *On the Use of Agentic Coding: Pull Requests on GitHub* (2026, moderate).
- **How the paper measured it:** 567 Claude Code pull requests against 567 matched human ones in 157 projects: share merged, share merged with no revision (55%), and the kind of each revision, classified by hand; style, refactoring and missing docs led.
- **Same measure on Compass:** the share of tasks finished with no follow-up commit, and the kind of each follow-up; conventions should cut the style and docs follow-ups.
- **Missing today:** a place for a project's conventions, a living rule that grows with you and the agents (IDEA-003); it needs its own spec.

## What the papers do that Compass's own measurement adopts

These are measurement practices, separate from the nine ideas: they make every Compass measurement trustworthy, whatever it measures.

| Practice | Paper that does it | Compass today | Adopted as |
|---|---|---|---|
| Real bugs with their fixing tests, filed after the models' training | *Less Is More*, *Mutation Testing* | planted bugs only | the shared yardstick above |
| Recall and precision together: a test that fails on correct code is a false alarm | *Less Is More*, *Hallucination to Consensus* | catches only | every check reports both |
| Repeated runs, and a fixed rule for a stable answer (right in at least 8 of 10 runs) | *Arash*, *Less Is More* (4 repeats), *Hallucination to Consensus* (3) | one run per bug | every bug run at least 3 times; a check counts as catching it only when it does so in most runs |
| Paired tests on the same items, corrected for many comparisons, with an effect size | *Arash*, *A-ProS*, *RAG Design Decisions*, *Hallucination to Consensus* | bootstrap intervals, one comparison at a time | yes/no outcomes compared bug by bug; with nine ideas tested, each result corrected for the number of comparisons, so one lucky result is not taken as real |
| One part removed at a time to see what each contributes | *Arash*, *Hallucination to Consensus*, *A-ProS* | done for one part (the post-build tester) | each idea with several parts is measured part by part |
| People check a sample of what a model graded, and agreement is reported | *Agent READMEs* (80%), *ELISA* (0.78), *RAG Design Decisions* (100 samples) | done once, for compaction answers | every model-graded measure carries a checked sample and its agreement |
| Does an agent's confidence track how well it does | *Confidence vs. Competence*, *A-ProS* | not measured | the validator's and reviewers' confidence compared with whether they were right |
| Extra cost per extra success | *Automated Prompt Engineering* | tokens compared only after results hold | every change reports extra tokens per extra bug caught |
| Success within 1, 2, 3 and 4 tries, and failures repeated from the try before | *A-ProS* | not measured | the fix-loop measures of section 8 |

## Your concerns, and where each is handled

| Your concern | Where it is handled |
|---|---|
| Planted bugs may be too obvious to show anything | real bugs from GitHub issues are the yardstick; planted bugs are only a quick check |
| How do we know a finding is valid? | each finding is graded against the real fix, with no one judging; false alarms are counted |
| Which "cheap" models, set per project or for all projects | [[PLAN-038-cheapest-model-routing]] picks the cheapest model per task; the model table with a per-project setting is [[SPEC-008-central-model-resolution-table]]; a setting for all projects at once is IDEA-005 |
| Buggy code must never leak, whatever happens to the session | section 3: bugs only in a throwaway copy outside the project, a byte-for-byte check of the project after every run |
| Agents asking needless questions | section 7: every spec is also tested complete, and a question about a complete spec counts against the change |
| Project conventions do not exist yet | section 9 and IDEA-003, which needs its own spec |
| A deeper review of Compass against the cost paper | section 6: a separate research task |

## Guards on every change

- Real bugs caught by nothing must not rise; false alarms must not rise.
- Instructions each agent reads at start must not grow more than 10%. Today: the session start about 3,500 tokens, the longest agent instructions about 4,000.

## Paper with no change to suggest

*Agentic Much? Adoption of Coding Agents on GitHub* (2026, strong) measured the share of 128,018 GitHub projects using coding agents (22% to 29%). Its only practical advice, marking every agent commit as agent-written, goes against your rule of no co-author lines.

> [!note]- Measurement details
> - Planted bugs: `bench/overhead/ablation.py`, the batch approved on 2026-11-26 in [[RESEARCH-station-ablation]]; caught = a test failing only with the bug present, or a finding within three lines of it. 44 bugs so far: 30 numbers raised by one, 9 `==`/`!=` swaps, 3 `and`/`or` swaps, 2 `<`/`<=` swaps; 34 Python, 10 Go. It refuses an output folder inside any git repository.
> - A change counts as better when the paired difference on the same bugs or tasks meets the section's threshold and its 95% interval excludes zero. Whole builds vary too much (standard deviation 0.45 in the share of goals met, [[RESEARCH-checking-cost-pilot]]), about 316 builds per side for one change.
> - Section 8's 90%: commit history of the 30 kept pilot projects; the builder's report is unparsed in 17 of 18 station-log rows today.
> - Paper measures were read from each paper's full text in the knowledge home by Kimi and checked against the text for SWE-Bench-Live in *Less Is More*, Defects4J and ConDefects in *Mutation Testing*, the repeated-failure result in *A-ProS* and ATSP in the prompt paper, plus five quoted numbers (15%, 62%, 76% against 44%, 85%).
