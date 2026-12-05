---
title: "Compass's Checks Are Measured on Real Bugs, the Way Research Measures Them"
type: spec
status: draft
confidence: medium
area: testing
tags: [testing, verification, measurement, kpi, benchmark]
ideas: ["[[IDEA-004-ideally-you-need-to-get]]", "[[IDEA-006-we-sshouled-never-have-buggy]]"]
summary: "whether a change makes Compass's tests, reviews and checks better is judged on real bugs from public projects, with each paper idea measured the way its paper measured it, and buggy code never leaking into a project"
created: 2026-12-05
updated: 2026-12-05
depends_on: ["[[RESEARCH-paper-kpis-baseline]]", "[[SPEC-034-verification-beyond-test-pass]]", "[[SPEC-013-test-quality]]"]
---

# Compass's Checks Are Measured on Real Bugs, the Way Research Measures Them

```mermaid
flowchart LR
  P["Problem: planted bugs may be too obvious,<br/>and nothing shows whether a finding is valid"] --> O["Outcome: each change is judged on real bugs,<br/>by the measure its paper used"]
```

> [!question] You decide
> Is this the need? Approving it lets research and a plan follow for the measurement and for all nine ideas in [[RESEARCH-paper-kpis-baseline]].

## Problem

Compass measures its checks (tests written before and after the code, code review, the final check) by planting small bugs in code its agents already finished. In your words: "how will we know if our planted bugs are good enough or if they are too obvious?" and "how do you know if the points that it caught are really valid?"

Nothing measures a check against bugs people actually reported, so a change can look better on easy planted bugs and help nothing on real ones. Findings are counted as caught or missed, never as false alarms, so a check that flags everything looks perfect. And the papers behind the nine ideas each measured their improvement in their own way; Compass measures none of them that way.

## Desired Outcome

Every change to Compass's checks is judged on real bugs: "ideally you need to get bugs from software that you can really see the bugs on github issues and you can test the unit tests against those." The agents never see the issue or the fix, and the real fix decides what counts as caught and what counts as a false alarm.

Each of the nine ideas is judged by the measure its own paper used, run on Compass, before and after the change:

1. tests written before the code, per small piece of behaviour
2. code review by a small panel, with findings that name the fix
3. tests written after the code, aimed at bugs the tests miss
4. security and speed rules for the agents that write code
5. the final check given only the code that matters
6. cost counted per extra bug caught
7. a vague spec noticed instead of guessed, without needless questions
8. fix loops that remember what failed and stop when stuck
9. project conventions the reviewers check against ([[SPEC-038-project-conventions-grow-with-the-work]])

Compass's own measurement is as trustworthy as the papers' was: you adopted the measurement practices the papers share, listed in [[RESEARCH-paper-kpis-baseline]], section "What the papers do that Compass's own measurement adopts".

KPI: [guess: every one of the nine ideas has a before-and-after number on the same real bugs or tasks, with its uncertainty stated; the measurement itself is repeatable, giving the same answer within its interval when run twice.]

## Constraints

- "we sshouled NEVER HAVE BUGGY CODE leaking under NO CIRCUMSTANCES": a bug written or planted for measurement never reaches a project's own files, even when a session is killed and restarted.
- A model cannot have learned the bugs from its training: [guess: bugs reported after the models' training cutoff come first].
- The agents do not ask needless questions to score better: a measure that rewards asking also counts questions asked where none was needed.

## Related

- [[SPEC-034-verification-beyond-test-pass]] defines when a task counts as done; this spec measures how well the checks behind it work.
- [[SPEC-013-test-quality]] sets the bar for a single test; this spec measures whole checks.
