---
title: "Measuring Compass's Checks on Real Bugs: Research Axes"
type: research
status: draft
confidence: low
area: testing
tags: [testing, verification, measurement, kpi, benchmark]
depends_on: ["[[SPEC-037-compass-checks-measured-on-real-bugs]]", "[[RESEARCH-paper-kpis-baseline]]"]
summary: "the nine questions research answers before a plan for measuring Compass's tests, reviews and checks on real reported bugs, and where each answer is sought"
created: 2026-12-05
updated: 2026-12-05
author: "orchestrator"
---

# Measuring Compass's Checks on Real Bugs: Research Axes

```mermaid
flowchart LR
  S["Need: judge every check<br/>on real bugs"] --> A1["1 Which real bugs"]
  S --> A2["2 Answer kept hidden"]
  S --> A3["3 A bug becomes a task"]
  S --> A4["4 Caught or false alarm"]
  S --> A5["5 Buggy code never leaks"]
  S --> A6["6 Each idea, its paper's measure"]
  S --> A7["7 Needless questions"]
  S --> A8["8 Cost and run size"]
  S --> A9["9 Same answer twice"]
  A1 & A2 & A3 & A4 & A5 & A6 & A7 & A8 & A9 --> R["Consolidated review, then a plan"]
```

> [!question] You decide
> Run research on these nine questions? Add your own under "Your questions"; they lead the list.

## Your questions

-

## Axes

1. **Which real bugs.** Which public collections of reported bugs come with the test that proves the fix, in which languages, how many were reported after the models' training cutoff, and how close they are to the work Compass's agents do. Sought in: the benchmark papers in the knowledge home (SWE-Bench-Live, SWE-bench Verified, Defects4J, ConDefects and newer ones), the collections' own repositories.
2. **The answer stays hidden.** How the agents get the code as it was before the fix without the issue, the fix, later commits or the web reaching them. Sought in: how the benchmark papers guard against leaks and memorised answers, Claude Code's documentation on sandboxed and offline runs.
3. **A real bug becomes a Compass task.** What the agents are given in place of the issue (a spec of the wanted behaviour, a failing report, nothing) so each check runs as it does in a real build, and how other benchmarks frame the same step. Sought in: the benchmark papers' task formats, Compass's build steps.
4. **Caught, or a false alarm.** How a finding is judged against the real fix by what it claims, not only where it points, and how the papers checked their graders against people on a sample. The station-ablation run credited one note on the right function for the wrong problem; this axis closes that gap. Sought in: the code-review and test-generation papers' grading methods, [[RESEARCH-station-ablation]].
5. **Buggy code never leaks.** Where throwaway copies live, how they are removed after a killed or restarted session, and how a byte-for-byte check proves the project is untouched after every run. Sought in: operating system and git behaviour for temporary copies and worktrees, the existing measurement harness, Compass's guard against destructive actions.
6. **Each idea, its paper's measure.** For each of the nine ideas in [[RESEARCH-paper-kpis-baseline]], the exact measure and data its paper used, whether the real-bug set can carry it, and how many runs give a before-and-after number with a useful interval. Sought in: the papers themselves, the baseline page.
7. **Needless questions.** How the papers on vague specs count questions asked when the spec was already complete, so a change that asks more never scores better for it. Sought in: the papers on ambiguity and clarifying questions in the knowledge home.
8. **Cost and run size.** Tokens per bug for each check, what cheaper models cost for the same run, and how many bugs fit the subscription per week. Sought in: the station-ablation token records, [[PLAN-038-cheapest-model-routing]].
9. **Same answer twice.** How the papers show their measurement is repeatable (repeated runs, seeds, intervals), and how Compass checks that two runs of the measurement agree. Sought in: the papers' methods, [[RESEARCH-letter-repeatability]].

## Grading

- [x] Researchers grade each finding's evidence (GRADE-style certainty: high, moderate, low), because some axes rest on published studies and others on local runs. Untick to refuse grading; research still runs.
