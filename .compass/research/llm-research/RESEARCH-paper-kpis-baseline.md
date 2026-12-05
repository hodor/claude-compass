---
title: "KPIs for changes drawn from 14 papers in the knowledge home, with their baselines"
type: research
status: draft
area: methodology
tags: [kpi, baseline, verification, testing, measurement]
created: 2026-12-04
updated: 2026-12-04
summary: "ten KPIs for the Compass changes 14 knowledge-home papers support, each with a formula, an instrument and a baseline measured before any change: planted-defect catch rates per checking station (pre-build tester 43%, builder review 80%, post-build tester 66%, validator 61% of 44 defects), escapes, checking cost per defect, fix-loop proxy, context size; three KPIs need a new instrument before they have a baseline"
---

# KPIs for changes drawn from 14 papers in the knowledge home, with their baselines

```mermaid
flowchart LR
  P["14 papers<br/>knowledge home"] --> C["12 candidate changes<br/>(last table)"]
  C --> K["10 KPIs"]
  K --> B1["7 baselines measured<br/>2026-12-04"]
  K --> B2["3 need a new instrument<br/>before a baseline exists"]
  B1 --> A["same measurement<br/>after each change"]
  B2 --> A
```

> [!question] You decide
> 1. Are these ten KPIs the yardstick each change must pass?
> 2. Build the three missing instruments (K7, K8, K9)? Building them spends no subscription; their baseline runs do, about 120 headless sessions (table under "Instruments still missing").

## How a change is judged

- **Paired, never whole builds.** Each KPI is measured on a fixed set (the same planted defects, the same specs, the same seed) before and after a change. A whole build's goal share, the share of its frozen goal items a judge scores as met, is no yardstick: in [[RESEARCH-checking-cost-pilot]] it varied with a standard deviation of 0.45 between builds of the same topic, so showing a drop of one goal item in ten at 95% confidence and 80% power takes about 316 builds per arm.
- **A change counts as better** when its paired difference meets the threshold in the "Better means" column and the 95% interval of that difference excludes zero. A guard KPI may not get worse beyond its threshold while the target KPI improves.
- **Task sizes.** S, M and L are the `complexity:` letters the planner gives each task (small, medium, large).
- **Where the baselines come from:** Compass 0.39.3, the 30 kept pilot projects under `C:\compass-overhead\projects`, and this repository.

## The KPIs

| ID | KPI | Formula | Instrument | Baseline (2026-12-04) | Better means | Papers |
|---|---|---|---|---|---|---|
| K1 | Pre-build tester catch rate | planted defects whose pre-build tests fail on the planted code and pass on the clean code / planted defects | `bench/overhead/ablation.py` | **19 / 44 = 43%** (S 7/16, M 6/14, L 6/14) | +10 points | Less Is More, Confidence vs. Competence |
| K2 | Builder review catch rate | planted defects a review finding points at, within three lines of the planted line or by its enclosing function / planted defects | `ablation.py` | **35 / 44 = 80%** | +5 points | Hallucination to Consensus, More than a Judge, Agentic Coding PRs |
| K3 | Post-build tester catch rate | planted defects a test the post-build tester wrote fails on and the clean code passes / planted defects | `ablation.py` | **29 / 44 = 66%** | +10 points | LLMs for Mutation Testing |
| K4 | Validator catch rate | planted defects the validator's failing report names by line or by file and function / planted defects | `ablation.py` | **27 / 44 = 61%** | +10 points | Arash |
| K5 | Escape rate (guard) | planted defects no station caught / planted defects | `ablation.py` | **8 / 44 = 18%** | no rise | every testing paper |
| K6 | Checking cost per defect (guard and target) | output tokens of the four checking sessions / defects read | token lines of `ablation.py report` | **about 18,000 output tokens per defect**, the validator about half | -20% with K1 to K5 not worse | Arash, Automated Prompt Engineering |
| K7 | Security and performance defect catch rate | planted security or performance defects any station catches / planted | `ablation.py` with three new defect classes | **not measured**; the builder, tester, validator and planner agents and the four shipped rules files hold no security or performance instruction | +15 points | Agent READMEs |
| K8 | Spec gap detection rate | task specs with one planted missing cue where the planner or pre-build tester flags the gap instead of guessing / planted specs | new probe | **not measured** | +15 points | Confidence vs. Competence, ELISA |
| K9 | First-pass rate and long loops | tasks closed by one builder pass / tasks; tasks needing 3 or more passes / tasks | `compass stations` (its `cycles` column), once the builder report is fixed | **proxy only**, read from commit subjects in the 30 pilot projects: 170 / 188 tasks = 90% have one `TASK-NNN:` builder commit, 8 / 188 have 3 or more. Commits miss retries inside a builder session, so the proxy overstates first-pass success | +5 points first pass, fewer long loops | A-ProS, "Should I Give Up Now?", RAG design decisions, More than a Judge |
| K10 | Context load (guard) | tokens each agent and the session start load before work (file bytes / 4) | `compass hot-path`, file sizes | session start 3,489; rules files 3,676; `CLAUDE.md` 1,804; builder 1,881; tester 2,316; validator 3,984 | no rise above 10% | Agent READMEs |

The 44 defects are the read part of the planted-defect batch approved 2026-11-26 ([[RESEARCH-station-ablation]]): 30 integer constants raised by one, 9 `==`/`!=` swaps, 3 `and`/`or` swaps, 2 `<`/`<=` style swaps; 34 in Python, 10 in Go. The rest of its 100 defects waits on the sandbox sign-in, which expired; K1 to K6 are restated on all of them when the batch finishes.

## Instruments still missing

| KPI | What gets built | Baseline run cost |
|---|---|---|
| K7 | Three defect classes added to `ablation.py`: an input check removed, a query or shell command built by string concatenation, a loop made quadratic | about 20 defects x 4 sessions = 80 sessions |
| K8 | A probe that removes one cue (the expected behaviour or an error case) from 20 finished task specs and runs the planner and the pre-build tester on each | about 40 sessions |
| K9 | The builder's report format fixed so `compass stations` parses it (17 of its 18 builder rows are unparsed today); first-pass rate then read from live builds | no extra sessions; about 40 tasks of normal building fill a baseline |

## The 14 papers and the changes they support

| Paper | Evidence | Change it supports | KPI |
|---|---|---|---|
| Agent READMEs: An Empirical Study of Context Files for Agentic Coding (2026) | moderate: 2,303 context files, observational; security is named in 14.8% of them | security and performance guardrails in the builder and its review | K7, K10 |
| Confidence vs. Competence: Misalignment in Judgment and Performance for Agentic Software Repair (2026) | moderate: 1,699 issues, ablations; models rated far more issues well specified than human annotators, who rated 61.7% so | the planner or pre-build tester checks a spec for missing cues and asks instead of guessing | K8, K1 |
| Less Is More: Failing Test Generation with Large Language Models (2026) | moderate: 300 programs | the pre-build tester writes failing tests per small unit of behaviour | K1 |
| Hallucination to Consensus: Multi-Agent LLMs for End-to-End JUnit Test Generation (2026) | moderate: 260 methods, injected bugs | the correctness review as a panel of cheap reviewers | K2, K6 |
| A Comprehensive Study on Large Language Models for Mutation Testing (2026) | strong: 851 real bugs, 7 models; LLM-made mutants found 76.47% of real bugs against 44.15% for rule-made ones | the post-build tester writes tests for mutants that survive | K3, K6 |
| Arash: Token-Efficient LLM-Assisted Crash Root Cause Analysis (2026) | moderate: 34 paired cases; 85.3% correct root causes | review and validator context cut to the data chain of the failure | K4, K6 |
| Automated Prompt Engineering for Cost-Effective Code Generation Using Evolutionary Algorithms (2026) | moderate: no variance reported | tokens per solved task as the cost measure | K6 |
| A-ProS: Towards Reliable Autonomous Programming through Multi-Model Feedback (2026) | moderate: 367 problems, small ablation | the fix-loop builder resumes with the history of its failed attempts | K9 |
| "Should I Give Up Now?" Investigating LLM Pitfalls in Software Engineering (2026) | moderate: 26 developers | stop and escalate after repeated failures that show no progress | K9 |
| More than a Judge: Agent-Human Interaction in Crowdsourced Testing Assessment (2026) | moderate: 20 testers | review findings written as the failed criterion plus the fix | K2, K9 |
| Understanding the Fundamental Design Decisions of Retrieval-Augmented Generation Systems (2026) | moderate: 3 models, 6 datasets | worked examples in the prompts of agents run on cheaper models | K9 |
| ELISA, a Requirements Elicitation Smart Agent (2026) | moderate: 4 projects | elicitation questions with example answers in `/compass:spec` | K8 |
| On the Use of Agentic Coding: An Empirical Study of Pull Requests on GitHub (2026) | moderate: 567 pull request pairs | project conventions handed to the style review | K2 |
| Agentic Much? Adoption of Coding Agents on GitHub (2026) | strong: 128,018 projects | none: its one change, an agent trailer on every commit, conflicts with the rule against `Co-Authored-By` lines | none |

Each paper's claim and change were read from its full text (the `.pdf.txt` beside the PDF in `F:\Knowledge`) by Kimi, a model from another family; the four numbers quoted in this table (14.8%, 61.7%, 76.47% against 44.15%, 85.3%) were checked against those texts.
