---
title: "Ideas from 14 papers, and how we will know each one made Compass better"
type: research
status: draft
area: methodology
tags: [kpi, baseline, verification, testing, measurement]
ideas: [IDEA-003, IDEA-004, IDEA-005, IDEA-006]
created: 2026-12-04
updated: 2026-12-05
summary: "nine ideas for Compass from 14 papers in the knowledge home, each with what the paper found, what would change and the number that shows whether it helped; the yardstick is real bugs from GitHub projects with their issues hidden from the agents, and planted bugs only a quick check: today Compass's checks catch 82% of planted bugs, the tests written before the code only 43%"
---

# Ideas from 14 papers, and how we will know each one made Compass better

```mermaid
flowchart LR
  G["Real bug from a GitHub project<br/>issue hidden from the agents"] --> C["Compass's checks<br/>review the change<br/>that caused it"]
  C --> J["Graded against the real fix<br/>and the test that proves it"]
  J --> K["Caught, missed,<br/>or a false alarm"]
```

> [!info] Since your last review
> - **Real bugs are the yardstick** (your note on sections 1 and 2): bugs reported in GitHub issues and fixed with a test, the issue hidden from the agents, every finding graded against the real fix. Planted bugs drop to a quick smoke check.
> - **False alarms are counted** for review and for the spec check (sections 2 and 7), so a change that catches more by flagging everything does not pass.
> - **Buggy code never leaves a throwaway copy** (section 3).
> - **Which models are "cheap"** is the routing plan already approved, [[PLAN-038-cheapest-model-routing]]; choosing models per project or for every project is recorded as its own idea.
> - **Project conventions** (section 9) and the **fix-loop lessons** (section 8) are new needs from your notes, each recorded as an idea.
> - Section 6 answers your question on cost.

> [!question] You decide
> 1. Build the real-bug yardstick first (about 40 bugs, about 160 Claude sessions for the first measurement), then try the ideas against it?
> 2. Which ideas are worth trying once it exists?

## How "better" is decided

**The yardstick: real bugs.** Projects on GitHub whose bugs were reported in an issue and fixed with a test. For each bug, the agents see the change that brought the bug in, never the issue or the fix. A check **caught** the bug when its test fails before the fix and passes after it, or when its finding points at the lines the fix changed. A finding anywhere else is counted as a **false alarm**. The real fix decides, so no one has to judge whether a finding was valid.

Two risks shape the choice of bugs: a model may remember a famous bug from its training, so bugs fixed after the models' training cutoff come first; and the bugs should be in Python and Go, the languages of Compass's own test projects.

**The quick check: planted bugs.** Small bugs planted in code Compass already finished (a `<` turned into `<=`, a number raised by one). They are too simple to prove a change helps, but they catch a change that breaks a check, in minutes. Today Compass's checks catch 36 of 44 (82%); 56 more are running.

Whole projects built from scratch are no yardstick: two builds of the same project differ so much that one change would need about 316 builds per side to show.

## 1. Tests written before the code: write them per small piece

- **Paper:** *Less Is More: Failing Test Generation with Large Language Models* (2026, 300 programs, moderate evidence). Splitting a program into small pieces and writing tests for each found twice as many bugs as writing tests for the whole program at once (66% against 31%).
- **Change:** the tester that writes tests before the code exists breaks each task into small behaviours and writes tests for each.
- **We know it helped when:** on the real bugs, these tests catch at least 10 points more.
- **Today:** real bugs not measured yet; planted bugs 43% (19 of 44), and on large tasks 6 of 14.

## 2. Code review: a small panel instead of one reviewer

- **Papers:** *Hallucination to Consensus* (2026, 260 methods, moderate): several model reviewers whose reasons a curator weighs wrote correct test checks 21 points more often than the best earlier tool. *More than a Judge* (2026, 20 testers, moderate): feedback that names the failed rule and the fix made people's next work better.
- **Change:** the review after each build runs as three reviewers on cheaper models, and each finding names what is wrong and how to fix it.
- **We know it helped when:** on the real bugs, review catches at least 5 points more, its false alarms do not rise, and checking costs no more than today.
- **Today:** real bugs not measured yet; planted bugs 80% (35 of 44), and 4 of them caught by review alone.
- **Which models:** [[PLAN-038-cheapest-model-routing]] sends each agent task to the cheapest model that fits, DeepSeek before Claude; choosing those models per project or for all projects is recorded as IDEA-005.

## 3. Tests written after the code: aim them at bugs the tests miss

- **Paper:** *A Comprehensive Study on Large Language Models for Mutation Testing* (2026, 851 real bugs, 7 models, strong evidence). Small deliberate bugs written by a model point to 76% of real bugs, against 44% for bugs made by fixed rules.
- **Change:** after a build, a cheaper model writes small bugs into the new code; any bug the tests miss gets a new test.
- **Buggy code never leaks:** the bugs exist only in a throwaway copy made outside the project folder; the project's files are never edited. A session killed halfway leaves a copy behind, never a change in the project, and the next run deletes leftover copies. The project folder is compared byte for byte before and after each run, and any difference fails the run. The planted-bug harness already refuses to plant inside any git repository.
- **We know it helped when:** on the real bugs, these tests catch at least 10 points more.
- **Today:** real bugs not measured yet; planted bugs 66% (29 of 44).

## 4. Security and speed rules for the agents that write code

- **Paper:** *Agent READMEs: An Empirical Study of Context Files for Agentic Coding* (2026, 2,303 instruction files, moderate). Teams tell agents how to test and structure code, but only 15% mention security and 15% speed.
- **Change:** the builder and its reviewers get a short list of security and speed rules.
- **We know it helped when:** on real security and speed bugs (reported issues whose fix adds an input check, stops a command built from pasted strings, or removes a needless slow loop), the checks catch at least 15 points more without more false alarms.
- **Today:** not measured. Compass's agent instructions hold no security or speed rule.

## 5. The final check: give it only the code that matters

- **Paper:** *Arash* (2026, 34 crash cases, moderate). Showing the model only the lines that lead to the failure found the right cause in 85% of cases (against 56%) and used half the tokens.
- **Change:** the final check and the review receive the changed lines and what they depend on, instead of reading around freely.
- **We know it helped when:** checking costs at least 20% fewer tokens per bug with no drop in real bugs caught.
- **Today:** about 18,000 output tokens per planted bug; the final check spends about half and catches 61% (27 of 44).

## 6. Cost per solved task

- **Paper:** *Automated Prompt Engineering for Cost-Effective Code Generation* (2026, moderate). Ranks methods by the extra tokens each spends per extra problem solved.
- **What Compass does today:** it compares the tokens of two versions only after checking that the cheaper one did not get worse results; it never divides the extra tokens by the extra work solved. That ratio is the paper's one measure Compass lacks, and sections 2, 3 and 5 are judged by it: extra tokens per extra real bug caught.
- **A deeper review of Compass against this paper** would cover its other method, rewriting prompts automatically and keeping the version that scores best. A reading of the paper for that is a separate research task.

## 7. Notice a vague spec instead of guessing, without asking needless questions

- **Papers:** *Confidence vs. Competence* (2026, 1,699 issues, moderate). Models judged almost every issue clear while people judged only 62% clear, and the models' confidence did not predict whether they would succeed. *ELISA* (2026, 4 projects, moderate): interview questions with example answers produced good requirements.
- **Change:** before writing tests, the agent checks the spec for a missing piece (what should happen, what counts as an error) and asks you only when two readings would lead to different code.
- **Needless questions are the risk** (your note): models tend to do whatever they are asked to do, so an agent asked to look for gaps finds gaps. Every test therefore runs on complete specs too, and a question asked about a complete spec is a needless one.
- **We know it helped when:** given 20 specs with one piece removed, the agents flag at least 15 points more of the gaps, and on the same 20 specs complete they ask on no more than 1 in 10.
- **Today:** not measured.

## 8. Fix loops: remember what failed, and stop when stuck

- **Papers:** *A-ProS* (2026, 367 problems, moderate): retrying with the history of failed attempts solved about twice as many hard problems and made fewer errors. *"Should I Give Up Now?"* (2026, 26 developers, moderate): each unhelpful answer raised the odds that a person gave up about 11 times. *Understanding the Design Decisions of RAG Systems* (2026, moderate): worked examples in the prompt lifted weaker models a lot.
- **Change:** a builder fixing a failure keeps its earlier attempts; after 3 failures with no progress it stops and escalates; agents on cheaper models get worked examples. A failure that repeats across tasks becomes a lesson, so the next builder starts with it.
- **We know it helped when:** at least 5 points more tasks pass on the first try, and fewer need 3 or more tries.
- **Today:** about 90% of 188 past tasks needed one builder commit, but that count misses retries inside a session; a real number fills in from normal work once the builder reports its retries.

## 9. Project conventions the reviewers check against

- **Paper:** *On the Use of Agentic Coding: Pull Requests on GitHub* (2026, 567 pull requests, moderate). Claude Code pull requests were merged 84% of the time; when they needed changes, style, refactoring and missing docs were the usual reasons.
- **Change:** each project keeps its conventions in one place, and the style reviewer checks every change against them.
- **Missing today** (your note): Compass has no place for a project's conventions. Like an ADR, a convention records a decision, but it is a living rule rather than a one-time ruling, and it grows as you and the agents work. Recorded as IDEA-003; it needs its own spec.
- **We know it helped when:** on real bugs whose fix was a convention, review catches more, and fewer review findings repeat across tasks.

## Guards on every change

- **Bugs caught by nothing** must not rise.
- **False alarms** must not rise.
- **Instructions each agent reads at start** must not grow more than 10%. Today: the session start about 3,500 tokens; the longest agent instructions about 4,000.

## Paper with no change to suggest

*Agentic Much? Adoption of Coding Agents on GitHub* (2026, 128,018 projects, strong): its only practical advice, marking every agent commit as agent-written, goes against your rule of no co-author lines.

> [!note]- How each number is measured
> - Planted bugs: the planted-bug run (`bench/overhead/ablation.py`), the batch approved on 2026-11-26 in [[RESEARCH-station-ablation]]. A bug counts as caught when a test fails only with the bug present, or when a review or final-check finding points within three lines of it. The 44 bugs read so far: 30 numbers raised by one, 9 `==`/`!=` swaps, 3 `and`/`or` swaps, 2 `<`/`<=` swaps; 34 in Python, 10 in Go. Its work copies live under `~/.compass/overhead`, and it refuses an output folder inside any git repository.
> - Real bugs: a new harness. Candidate sources are bug collections that pair each bug with its fixing test, and recent GitHub issues fixed after the models' training cutoff. Choosing them is the first step of building it.
> - Section 7: a probe that runs the planner and the pre-build tester on 20 finished task specs, each once complete and once with one piece removed.
> - Section 8: today's figure is read from the commit history of the 30 kept pilot projects; the real figure comes from `compass stations` once the builder's report is parsed (17 of its 18 builder rows are unparsed today).
> - Guards: `compass hot-path` and file sizes divided by 4.
> - A change counts as better when the difference on the same bugs or specs meets the section's threshold and its 95% interval excludes zero. Whole builds vary with a standard deviation of 0.45 in the share of goals met, from [[RESEARCH-checking-cost-pilot]], hence the 316 builds.
> - Paper findings were read from each paper's full text in the knowledge home by Kimi; four quoted numbers (15%, 62%, 76% against 44%, 85%) were checked against the text.
