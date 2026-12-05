---
title: "Ideas from 14 papers, and how we will know each one made Compass better"
type: research
status: draft
area: methodology
tags: [kpi, baseline, verification, testing, measurement]
created: 2026-12-04
updated: 2026-12-05
summary: "twelve changes to Compass suggested by 14 papers in the knowledge home, each with what the paper found, what would change, the number that shows whether it helped and that number today: Compass's checks catch 82% of planted bugs, the pre-build tests only 43%, and each bug costs about 18,000 output tokens to check"
---

# Ideas from 14 papers, and how we will know each one made Compass better

```mermaid
flowchart LR
  B["Bug planted<br/>in finished code"] --> T1["Tests written<br/>before the code<br/>catch 43%"]
  B --> R["Code review<br/>catches 80%"]
  B --> T2["Tests written<br/>after the code<br/>catch 66%"]
  B --> V["Final check<br/>catches 61%"]
  T1 & R & T2 & V --> E["18% caught<br/>by nothing"]
```

> [!info] Since your last review
> Each idea is now one section that holds everything about it: what the paper found, what would change in Compass, how we would know it helped, and the number today. File and tool names are gone; how each number is measured sits in a folded note at the end.

> [!question] You decide
> 1. Which ideas are worth trying? Each section ends with its cost.
> 2. Three ideas have no number yet (sections 4, 7, 8). Measuring them first costs about 120 Claude sessions in all.

## How "better" is decided

We plant real-looking bugs in code that Compass agents already finished (a `<` turned into `<=`, a number raised by one) and count which of Compass's checks catch them. The same bugs are planted again after a change, so the only difference is the change. So far 44 bugs have been checked; 56 more are running.

Whole projects built from scratch are no yardstick: two builds of the same project differ so much that one change would need about 316 builds per side to show.

**Today: Compass catches 36 of 44 planted bugs (82%) and spends about 18,000 output tokens checking each one.**

## 1. Tests written before the code: write them per small piece

- **Paper:** *Less Is More: Failing Test Generation with Large Language Models* (2026, 300 programs, moderate evidence). Splitting a program into small pieces and writing tests for each piece found twice as many bugs as writing tests for the whole program at once (66% against 31%).
- **Change:** the tester that writes tests before the code exists breaks each task into small behaviours and writes tests for each.
- **We know it helped when:** these tests catch at least 10 points more of the planted bugs.
>> but how will we know if our planted bugs are good enough or if they are too obvious?
>> ideally you need to get bugs from software that you can really see the bugs on github issues and you can test the unit tests against those. 
- **Today:** 43% (19 of 44). On large tasks it falls to 6 of 14.
- **Cost:** one prompt change; measuring again reuses the same bugs.

## 2. Code review: a small panel instead of one reviewer

- **Papers:** *Hallucination to Consensus* (2026, 260 methods, moderate): several model reviewers whose reasons a curator weighs wrote correct test checks 21 points more often than the best earlier tool. *More than a Judge* (2026, 20 testers, moderate): feedback that names the failed rule and the fix made people's next work better.
- **Change:** the review after each build runs as three cheap reviewers, and each finding names what is wrong and how to fix it.
>> cheap here needs to be something that is very clear, we need to get compass to use other claude models OR other models like deepseek and others, should be something we can configure per project or for compass for all projects
- **We know it helped when:** review catches at least 5 points more, and checking does not cost more than today.
>> how do you know if the points that it caught are really valid? again, same problem as above and similar solution, do it with code on github that has good github issues and hide the issues from the agents and you review with that.
- **Today:** 80% (35 of 44). Review is already the strongest check: 4 bugs were caught by review and nothing else.
- **Cost:** three cheap-model calls per review in place of one Claude call.

## 3. Tests written after the code: aim them at bugs the tests miss

- **Paper:** *A Comprehensive Study on Large Language Models for Mutation Testing* (2026, 851 real bugs, 7 models, strong evidence). Small deliberate bugs written by a model point to 76% of real bugs, against 44% for bugs made by fixed rules.
- **Change:** after a build, a cheap model plants small bugs in the new code; any bug the tests miss gets a new test.
- **We know it helped when:** these tests catch at least 10 points more.
>> this sounds straight forward, just ensure the release code won't go with the bugs, need to be something that will automatically be removed after the agents are done even if I kill the session and restart we sshouled NEVER HAVE BUGGY CODE leaking under NO CIRCUMSTANCES
- **Today:** 66% (29 of 44).
- **Cost:** about 20 to 50 cheap-model bug variants per task, plus running the tests on each.

## 4. Security and speed rules for the agents that write code

- **Paper:** *Agent READMEs: An Empirical Study of Context Files for Agentic Coding* (2026, 2,303 instruction files, moderate). Teams tell agents how to test and structure code, but only 15% mention security and 15% speed.
- **Change:** the builder and its reviewers get a short list of security and speed rules.
- **We know it helped when:** planted security and speed bugs (a missing input check, a command built by gluing strings, a loop made needlessly slow) are caught at least 15 points more often.
>> same as concerns above, I'll let you figure out 
- **Today:** not measured. Compass's agent instructions hold no security or speed rule.
- **Cost:** measuring first: about 80 sessions.

## 5. The final check: give it only the code that matters

- **Paper:** *Arash* (2026, 34 crash cases, moderate). Showing the model only the lines that lead to the failure found the right cause in 85% of cases (against 56%) and used half the tokens.
- **Change:** the final check and the review receive the changed lines and what they depend on, instead of reading around freely.
- **We know it helped when:** checking costs at least 20% fewer tokens per bug with no drop in bugs caught.
>> great this one is straightforward
- **Today:** about 18,000 output tokens per bug; the final check spends about half and catches 61% (27 of 44).
- **Cost:** a change in how the check is briefed.

## 6. Cost measured per solved task

- **Paper:** *Automated Prompt Engineering for Cost-Effective Code Generation* (2026, moderate). Ranks methods by the extra tokens each one spends per extra problem solved.
- **Change:** no change to how Compass works; this is the cost yardstick that sections 2, 3 and 5 are judged by.

>> we already rank methods by extra tokens? maybe we need a deeper review of compass against the paper?
- **Today:** 18,000 output tokens per planted bug checked.

## 7. Notice a vague spec instead of guessing

- **Papers:** *Confidence vs. Competence* (2026, 1,699 issues, moderate). Models judged almost every issue clear, while people judged only 62% clear, and the models' confidence did not predict whether they would succeed. *ELISA* (2026, 4 projects, moderate): an agent asking interview questions with example answers produced good requirements.
- **Change:** before writing tests, the agent checks the spec for missing pieces (what should happen, what counts as an error) and asks you instead of guessing; `/compass:spec` offers example answers with its questions.
- **We know it helped when:** given 20 specs with one piece removed, the agents flag at least 15 points more of the gaps.
>> I mean sure but be careful to not create stupid questions and overburden the humans, which is a big problem with AI that often overffits to whatever you ask it to do.
- **Today:** not measured.
- **Cost:** measuring first: about 40 sessions.

## 8. Fix loops: remember what failed, and stop when stuck

- **Papers:** *A-ProS* (2026, 367 problems, moderate): retrying with the history of failed attempts solved about twice as many hard problems and made fewer errors. *"Should I Give Up Now?"* (2026, 26 developers, moderate): each unhelpful answer raised the odds that a person gave up about 11 times. *Understanding the Design Decisions of RAG Systems* (2026, moderate): worked examples in the prompt lifted weaker models a lot.
- **Change:** a builder fixing a failure keeps its earlier attempts; after 3 failures with no progress it stops and escalates; agents on cheaper models get worked examples.
>> that's good and could be something that we improve on the lessons or other mechanisms
- **We know it helped when:** at least 5 points more tasks pass on the first try, and fewer need 3 or more tries.
- **Today:** about 90% of 188 past tasks needed one builder commit, but that count misses retries inside a session. A real number needs a small fix to how the builder reports, then about 40 tasks of normal work.
- **Cost:** no extra sessions; the number fills in as work runs.

## 9. Project conventions handed to the style reviewer

- **Paper:** *On the Use of Agentic Coding: Pull Requests on GitHub* (2026, 567 pull requests, moderate). Claude Code pull requests were merged 84% of the time; when they needed changes, style, refactoring and missing docs were the usual reasons.
- **Change:** the style reviewer receives the project's own conventions.
>> right! we need this! and a way to setup the conventions of a project, we don't have this now! it's like an ADR but a bit different. should grow organically and dynamically with the human + ai agents.
- **We know it helped when:** review catch rate rises (section 2's number).

## Guards on every change

- **Bugs caught by nothing** must not rise above today's 18% (8 of 44).
- **Instructions each agent reads at start** must not grow more than 10%. Today: the session start about 3,500 tokens; the longest agent instructions about 4,000.

## Paper with no change to suggest

*Agentic Much? Adoption of Coding Agents on GitHub* (2026, 128,018 projects, strong): its only practical advice, marking every agent commit as agent-written, goes against your rule of no co-author lines.

> [!note]- How each number is measured
> - Sections 1, 2, 3, 5 and the guards: the planted-bug run (`bench/overhead/ablation.py`), the batch approved on 2026-11-26 in [[RESEARCH-station-ablation]]. A bug counts as caught when a test fails only with the bug present, or when a review or final-check finding points within three lines of it. The 44 bugs read so far: 30 numbers raised by one, 9 `==`/`!=` swaps, 3 `and`/`or` swaps, 2 `<`/`<=` swaps; 34 in Python, 10 in Go. Numbers are restated on all 100 when the run finishes.
> - Section 4: three new bug kinds added to the same run, about 20 bugs.
> - Section 7: a new probe that removes one piece from 20 finished task specs and runs the planner and the pre-build tester on each.
> - Section 8: today's figure is read from the commit history of the 30 kept pilot projects; the real figure comes from `compass stations` once the builder's report is parsed (17 of its 18 builder rows are unparsed today).
> - Guards: `compass hot-path` and file sizes divided by 4.
> - A change counts as better when the difference on the same bugs or specs meets the section's threshold and its 95% interval excludes zero. Whole builds vary with a standard deviation of 0.45 in the share of goals met, from [[RESEARCH-checking-cost-pilot]], hence the 316 builds.
> - Paper findings were read from each paper's full text in the knowledge home by Kimi; four quoted numbers (15%, 62%, 76% against 44%, 85%) were checked against the text.
